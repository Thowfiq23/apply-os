import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { VaultView } from "@/components/vault/VaultView";
import { api } from "@/lib/api";
import type { VaultUpdateRequest } from "@/lib/schemas";
import { vaultFixture } from "@/test/fixtures";

vi.mock("@/lib/api", () => ({
  api: {
    getVault: vi.fn(),
    updateVault: vi.fn(),
    listChunks: vi.fn(),
    listQaMemory: vi.fn(),
    createChunk: vi.fn(),
    updateChunk: vi.fn(),
    deleteChunk: vi.fn(),
    updateQaMemory: vi.fn(),
    deleteQaMemory: vi.fn(),
    previewResume: vi.fn(),
  },
  describeApiError: (error: unknown) =>
    error instanceof Error ? error.message : "Unexpected client error.",
  isApiClientError: (error: unknown): boolean =>
    typeof error === "object" && error !== null && "status" in error,
}));

const mockedApi = vi.mocked(api);
const missingVaultError = Object.assign(new Error("knowledge vault is not configured"), {
  status: 404,
});

beforeEach(() => {
  mockedApi.listChunks.mockResolvedValue([]);
  mockedApi.listQaMemory.mockResolvedValue([]);
});

describe("VaultView first-time setup", () => {
  it("renders the creation form when GET reports that no vault exists", async () => {
    mockedApi.getVault.mockRejectedValue(missingVaultError);
    render(<VaultView />);

    expect(
      await screen.findByRole("button", { name: /create knowledge vault/i }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/no knowledge vault yet/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Legal degree title")).not.toHaveAttribute("readonly");
  });

  it("creates the first vault through the typed API and unlocks the saved view", async () => {
    const user = userEvent.setup();
    mockedApi.getVault.mockRejectedValue(missingVaultError);
    const createdVault = {
      ...vaultFixture,
      full_name: "New User",
      email: "new@example.test",
      active_chunk_count: 0,
      profile_json: {
        ...vaultFixture.profile_json,
        degree_legal_title: "B.Tech in Artificial Intelligence and Data Science",
      },
    };
    mockedApi.updateVault.mockResolvedValue(createdVault);
    render(<VaultView />);

    await screen.findByRole("button", { name: /create knowledge vault/i });
    await user.type(screen.getByLabelText("Full name"), "New User");
    await user.type(screen.getByLabelText("Email"), "new@example.test");
    await user.type(
      screen.getByLabelText("Legal degree title"),
      "B.Tech in Artificial Intelligence and Data Science",
    );
    await user.click(screen.getByRole("button", { name: /create knowledge vault/i }));

    await waitFor(() => expect(mockedApi.updateVault).toHaveBeenCalledTimes(1));
    const payload = mockedApi.updateVault.mock.calls[0]?.[0] as VaultUpdateRequest;
    expect(payload.full_name).toBe("New User");
    expect(payload.profile_json?.degree_legal_title).toBe(
      "B.Tech in Artificial Intelligence and Data Science",
    );

    expect(await screen.findByText("Knowledge vault created.")).toBeInTheDocument();
    expect(await screen.findByText("Profile & degree integrity")).toBeInTheDocument();
    expect(screen.getByLabelText("Legal degree title")).toHaveAttribute("readonly");
  });
});
