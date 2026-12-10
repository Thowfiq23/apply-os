"""Offline ATS replay registry, local HTTP fixture server, and guarded action runner."""

from __future__ import annotations

import threading
from enum import StrEnum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Self, cast
from urllib.parse import quote, unquote, urlparse

from pydantic import Field, model_validator

from apply_os.browser.models import ActionResult, BrowserActionError, DomSnapshot
from apply_os.domain.models import ApplyErrorCode, AtsProvider, StrictModel

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from types import TracebackType

    from apply_os.browser.adapters import BrowserSession

__all__ = [
    "ATS_FIXTURES",
    "AtsFixtureSpec",
    "FormReplayRunner",
    "LocalAtsReplayServer",
    "ReplayAction",
    "ReplayActionType",
    "ReplayReceipt",
    "ReplayRunResult",
    "ReplayStep",
]

_CONFIRMATION_URL_TOKENS = (
    "thank-you",
    "thank_you",
    "confirmation",
    "submitted",
    "success",
    "application-received",
)
_CONFIRMATION_TITLE_TOKENS = (
    "thank you",
    "application submitted",
    "application received",
    "submission confirmed",
    "confirmation",
)


class AtsFixtureSpec(StrictModel):
    """One sanitized offline ATS fixture and its expected challenge markers."""

    provider: AtsProvider
    fixture_name: str
    display_name: str
    has_captcha: bool = False
    has_otp_prompt: bool = False


ATS_FIXTURES: tuple[AtsFixtureSpec, ...] = (
    AtsFixtureSpec(
        provider=AtsProvider.GREENHOUSE,
        fixture_name="greenhouse_standard.html",
        display_name="Greenhouse standard application",
    ),
    AtsFixtureSpec(
        provider=AtsProvider.LEVER,
        fixture_name="lever_standard.html",
        display_name="Lever standard application",
    ),
    AtsFixtureSpec(
        provider=AtsProvider.ASHBY,
        fixture_name="ashby_combobox.html",
        display_name="Ashby React combobox application",
    ),
    AtsFixtureSpec(
        provider=AtsProvider.WORKDAY,
        fixture_name="workday_captcha_otp.html",
        display_name="Workday CAPTCHA and OTP verification",
        has_captcha=True,
        has_otp_prompt=True,
    ),
    AtsFixtureSpec(
        provider=AtsProvider.ICIMS,
        fixture_name="icims_multi_step.html",
        display_name="iCIMS two-step application",
    ),
    AtsFixtureSpec(
        provider=AtsProvider.SUCCESSFACTORS,
        fixture_name="successfactors_major_dropdown.html",
        display_name="SAP SuccessFactors large major dropdown",
    ),
    AtsFixtureSpec(
        provider=AtsProvider.SMARTRECRUITERS,
        fixture_name="smartrecruiters_standard.html",
        display_name="SmartRecruiters standard application",
    ),
)


class ReplayActionType(StrEnum):
    """Deterministic action kinds supported by the fixture replay runner."""

    FILL_TEXT = "fill_text"
    SELECT_OPTION = "select_option"
    FILL_COMBOBOX = "fill_combobox"
    SET_CHECKED = "set_checked"
    UPLOAD_FILE = "upload_file"
    CLICK_AND_SETTLE = "click_and_settle"


class ReplayAction(StrictModel):
    """A single typed browser action in an offline replay scenario."""

    action: ReplayActionType
    field_id: str
    value: str | None = None
    query: str | None = None
    option_text: str | None = None
    checked: bool | None = None
    settle_ms: int = Field(default=400, ge=0)

    @model_validator(mode="after")
    def _validate_payload(self) -> Self:
        if self.action is ReplayActionType.FILL_TEXT and self.value is None:
            raise ValueError("fill_text requires value")
        if self.action is ReplayActionType.SELECT_OPTION and self.option_text is None:
            raise ValueError("select_option requires option_text")
        if self.action is ReplayActionType.FILL_COMBOBOX and (
            self.query is None or self.option_text is None
        ):
            raise ValueError("fill_combobox requires query and option_text")
        if self.action is ReplayActionType.SET_CHECKED and self.checked is None:
            raise ValueError("set_checked requires checked")
        if self.action is ReplayActionType.UPLOAD_FILE and self.value is None:
            raise ValueError("upload_file requires value")
        return self


class ReplayStep(StrictModel):
    """One completed action and the re-observed snapshot that followed it."""

    index: int = Field(ge=1)
    action: ReplayAction
    result: ActionResult


class ReplayReceipt(StrictModel):
    """Deterministic proof-of-replay artifact captured at the final state."""

    fixture_name: str
    final_snapshot: DomSnapshot
    step_count: int = Field(ge=0)
    confirmation_detected: bool
    screenshot_webp: bytes


class ReplayRunResult(StrictModel):
    """Full replay result including every step and the final receipt."""

    receipt: ReplayReceipt
    steps: list[ReplayStep]


class FormReplayRunner:
    """Replay typed actions against a session with stall and step-budget guards."""

    def __init__(
        self,
        session: BrowserSession,
        *,
        fixture_name: str,
        max_steps: int = 12,
        stall_repeat_limit: int = 3,
    ) -> None:
        if not fixture_name:
            raise ValueError("fixture_name must not be empty")
        if max_steps < 1:
            raise ValueError("max_steps must be at least 1")
        if stall_repeat_limit < 2:
            raise ValueError("stall_repeat_limit must be at least 2")
        self._session = session
        self._fixture_name = fixture_name
        self._max_steps = max_steps
        self._stall_repeat_limit = stall_repeat_limit

    async def run(
        self,
        start_url: str,
        actions: Sequence[ReplayAction],
    ) -> ReplayRunResult:
        """Navigate, execute every action, and capture a confirmation receipt."""
        initial = await self._session.goto(start_url)
        last_hash = initial.dom_state_hash
        hash_repeats = 1
        steps: list[ReplayStep] = []

        for index, action in enumerate(actions, start=1):
            if index > self._max_steps:
                raise BrowserActionError(
                    ApplyErrorCode.ATS_SELECTOR_DRIFT,
                    f"replay step budget exceeded ({self._max_steps})",
                )

            snapshot = await self._execute(action)
            steps.append(
                ReplayStep(
                    index=index,
                    action=action,
                    result=ActionResult(success=True, snapshot=snapshot),
                )
            )

            if snapshot.dom_state_hash == last_hash:
                hash_repeats += 1
            else:
                last_hash = snapshot.dom_state_hash
                hash_repeats = 1
            if hash_repeats >= self._stall_repeat_limit:
                raise BrowserActionError(
                    ApplyErrorCode.ATS_SELECTOR_DRIFT,
                    f"DOM hash repeated {hash_repeats} times without progress",
                )

        final_snapshot = steps[-1].result.snapshot if steps else initial
        screenshot = await self._session.capture_webp_screenshot()
        receipt = ReplayReceipt(
            fixture_name=self._fixture_name,
            final_snapshot=final_snapshot,
            step_count=len(steps),
            confirmation_detected=self._is_confirmation(final_snapshot),
            screenshot_webp=screenshot,
        )
        return ReplayRunResult(receipt=receipt, steps=steps)

    async def _execute(self, action: ReplayAction) -> DomSnapshot:
        session = self._session
        match action.action:
            case ReplayActionType.FILL_TEXT:
                await session.fill_text(
                    action.field_id,
                    self._required(action.value, "value"),
                )
            case ReplayActionType.SELECT_OPTION:
                await session.select_option(
                    action.field_id,
                    self._required(action.option_text, "option_text"),
                )
            case ReplayActionType.FILL_COMBOBOX:
                await session.fill_combobox(
                    action.field_id,
                    self._required(action.query, "query"),
                    self._required(action.option_text, "option_text"),
                )
            case ReplayActionType.SET_CHECKED:
                checked = action.checked
                if checked is None:
                    raise BrowserActionError(
                        ApplyErrorCode.ATS_SELECTOR_DRIFT,
                        "set_checked requires a checked value",
                    )
                await session.set_checked(action.field_id, checked)
            case ReplayActionType.UPLOAD_FILE:
                await session.upload_file(
                    action.field_id,
                    self._required(action.value, "value"),
                )
            case ReplayActionType.CLICK_AND_SETTLE:
                return await session.click_and_settle(
                    action.field_id,
                    settle_ms=action.settle_ms,
                )
        return await session.snapshot()

    @staticmethod
    def _required(value: str | None, name: str) -> str:
        if value is None:
            raise BrowserActionError(
                ApplyErrorCode.ATS_SELECTOR_DRIFT,
                f"replay action is missing {name}",
            )
        return value

    @staticmethod
    def _is_confirmation(snapshot: DomSnapshot) -> bool:
        path = urlparse(snapshot.url).path.casefold()
        if any(token in path for token in _CONFIRMATION_URL_TOKENS):
            return True
        title = snapshot.page_title.casefold()
        return any(token in title for token in _CONFIRMATION_TITLE_TOKENS)


class _ReplayHttpServer(ThreadingHTTPServer):
    """Threaded loopback server that only resolves allowlisted fixture names."""

    daemon_threads = True
    allow_reuse_address = True

    fixtures_dir: Path
    fixture_names: frozenset[str]

    def __init__(
        self,
        server_address: tuple[str, int],
        fixtures_dir: Path,
        fixture_names: frozenset[str],
    ) -> None:
        self.fixtures_dir = fixtures_dir
        self.fixture_names = fixture_names
        super().__init__(server_address, _FixtureRequestHandler)


class _FixtureRequestHandler(BaseHTTPRequestHandler):
    server_version = "ApplyOSReplay/1.0"
    sys_version = ""

    def do_GET(self) -> None:
        self._serve(send_body=True)

    def do_HEAD(self) -> None:
        self._serve(send_body=False)

    def _serve(self, *, send_body: bool) -> None:
        server = cast("_ReplayHttpServer", self.server)
        request_path = unquote(urlparse(self.path).path)
        name = request_path[1:] if request_path.startswith("/") else request_path
        if (
            not name
            or ":" in name
            or "/" in name
            or "\\" in name
            or PurePosixPath(name).name != name
            or name not in server.fixture_names
        ):
            self.send_error(404, "Fixture not found")
            return

        try:
            data = (server.fixtures_dir / name).read_bytes()
        except OSError:
            self.send_error(404, "Fixture not found")
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if send_body:
            self.wfile.write(data)

    def log_message(self, format_string: str, *args: object) -> None:
        del format_string, args


class LocalAtsReplayServer:
    """Loopback-only HTTP server for deterministic ATS fixture replay."""

    def __init__(
        self,
        fixtures_dir: Path | str,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        fixture_names: Collection[str] | None = None,
    ) -> None:
        self._fixtures_dir = Path(fixtures_dir)
        if not self._fixtures_dir.is_dir():
            raise ValueError(f"fixtures directory does not exist: {self._fixtures_dir}")

        if fixture_names is None:
            discovered = tuple(sorted(path.name for path in self._fixtures_dir.glob("*.html")))
        else:
            discovered = tuple(fixture_names)
        if not discovered:
            raise ValueError("at least one HTML fixture is required")
        for name in discovered:
            if (
                not name.endswith(".html")
                or PurePosixPath(name).name != name
                or "/" in name
                or "\\" in name
                or ":" in name
            ):
                raise ValueError(f"invalid fixture name: {name!r}")

        self._fixture_names = frozenset(discovered)
        self._host = host
        self._port = port
        self._server: _ReplayHttpServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    @property
    def base_url(self) -> str:
        if self._server is None:
            raise RuntimeError("replay server has not been started")
        address = self._server.server_address
        port = int(address[1])
        return f"http://{self._host}:{port}"

    def url_for(self, fixture_name: str) -> str:
        if fixture_name not in self._fixture_names:
            raise ValueError(f"fixture is not served: {fixture_name!r}")
        return f"{self.base_url}/{quote(fixture_name)}"

    def start(self) -> None:
        if self._server is not None:
            raise RuntimeError("replay server is already started")
        server = _ReplayHttpServer(
            (self._host, self._port),
            self._fixtures_dir,
            self._fixture_names,
        )
        thread = threading.Thread(
            target=server.serve_forever,
            name="applyos-ats-replay",
            daemon=True,
        )
        try:
            thread.start()
        except Exception:
            server.server_close()
            raise
        self._server = server
        self._thread = thread

    def stop(self) -> None:
        server = self._server
        thread = self._thread
        if server is None:
            return
        server.shutdown()
        server.server_close()
        if thread is not None:
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError("replay server thread did not stop")
        self._server = None
        self._thread = None

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc, traceback
        self.stop()
