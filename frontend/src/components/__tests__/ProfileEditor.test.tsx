import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ProfileEditor } from "@/components/vault/ProfileEditor";
import { vaultFixture } from "@/test/fixtures";

describe("ProfileEditor", () => {
  it("keeps the legal degree title immutable and saves the verbatim value", async () => {
    const user = userEvent.setup();
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<ProfileEditor vault={vaultFixture} onSave={onSave} />);

    const degreeInput = screen.getByLabelText("Legal degree title");
    expect(degreeInput).toHaveValue("B.Tech in Artificial Intelligence and Data Science");
    expect(degreeInput).toHaveAttribute("readonly");

    const nameInput = screen.getByLabelText("Full name");
    await user.clear(nameInput);
    await user.type(nameInput, "Ada Byron");

    await user.click(screen.getByRole("button", { name: /save vault/i }));

    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const payload = onSave.mock.calls[0]?.[0] as {
      full_name: string;
      profile_json: typeof vaultFixture.profile_json;
    };
    expect(payload.full_name).toBe("Ada Byron");
    expect(payload.profile_json.degree_legal_title).toBe(
      "B.Tech in Artificial Intelligence and Data Science",
    );
    expect(payload.profile_json.major_dropdown_priority).toEqual(
      vaultFixture.profile_json.major_dropdown_priority,
    );
  });

  it("keeps student and full-time facts operator-controlled", async () => {
    const user = userEvent.setup();
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<ProfileEditor vault={vaultFixture} onSave={onSave} />);

    const student = screen.getByLabelText("Current student");
    expect(student).toBeChecked();
    await user.click(student);
    await user.click(screen.getByRole("button", { name: /save vault/i }));

    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const payload = onSave.mock.calls[0]?.[0] as {
      profile_json: typeof vaultFixture.profile_json;
    };
    expect(payload.profile_json.is_current_student).toBe(false);
    expect(payload.profile_json.available_for_full_time_now).toBe(false);
  });

  it("allows entering the legal degree title only while creating the vault", async () => {
    const user = userEvent.setup();
    const onSave = vi.fn().mockResolvedValue(undefined);
    const emptyVault = {
      ...vaultFixture,
      full_name: "",
      email: "",
      phone: "",
      location_city: "",
      location_country: "",
      updated_at: null,
      active_chunk_count: 0,
      profile_json: {
        ...vaultFixture.profile_json,
        degree_legal_title: "",
        degree_level: "",
        institution: "",
        cgpa: 0,
        expected_graduation_year: 0,
      },
    };
    render(<ProfileEditor vault={emptyVault} onSave={onSave} creating />);

    const degreeInput = screen.getByLabelText("Legal degree title");
    expect(degreeInput).not.toHaveAttribute("readonly");
    expect(screen.getByRole("button", { name: /create knowledge vault/i })).toBeInTheDocument();

    await user.type(screen.getByLabelText("Full name"), "New User");
    await user.type(screen.getByLabelText("Email"), "new@example.test");
    await user.type(degreeInput, "B.Tech in Artificial Intelligence and Data Science");
    await user.click(screen.getByRole("button", { name: /create knowledge vault/i }));

    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const payload = onSave.mock.calls[0]?.[0] as {
      profile_json: typeof vaultFixture.profile_json;
    };
    expect(payload.profile_json.degree_legal_title).toBe(
      "B.Tech in Artificial Intelligence and Data Science",
    );
  });
});
