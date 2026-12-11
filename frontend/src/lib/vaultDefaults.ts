import type { VaultResponse } from "@/lib/schemas";

const EMPTY_VAULT_ID = "00000000-0000-0000-0000-000000000000";

/**
 * Client-side placeholder for first-run setup. Factual fields start blank or
 * neutral; only the contract-required ATS fallback lists are pre-populated.
 */
export const EMPTY_VAULT: VaultResponse = {
  id: EMPTY_VAULT_ID,
  full_name: "",
  email: "",
  phone: "",
  location_city: "",
  location_country: "",
  profile_json: {
    degree_legal_title: "",
    degree_level: "",
    institution: "",
    cgpa: 0,
    cgpa_scale: 10,
    expected_graduation_year: 0,
    is_current_student: false,
    available_for_full_time_now: false,
    notice_period_days: 0,
    requires_sponsorship: false,
    work_authorized_countries: [],
    links: {
      github: null,
      linkedin: null,
      portfolio: null,
    },
    coding_profiles: [],
    major_dropdown_priority: {
      ai_data: ["B.Tech in Artificial Intelligence and Data Science"],
      cse_swe: ["B.Tech in Computer Science and Engineering"],
    },
    track_coursework: {
      swe_backend: [],
      fullstack: [],
      ai_ml_agentic: [],
      data_engineering: [],
    },
    track_skill_order: {
      swe_backend: [],
      fullstack: [],
      ai_ml_agentic: [],
      data_engineering: [],
    },
    skills_by_category: {},
  },
  preferences_json: {
    target_domains: [],
    min_ctc_lpa: 0,
    max_yoe_required: 0,
    accepted_degree_patterns: [],
    rejected_degree_patterns: [],
    blocked_companies: [],
    preferred_locations: [],
    remote_ok: false,
    min_fit_score: 0,
  },
  base_typst_template: "= Resume",
  updated_at: null,
  active_chunk_count: 0,
};
