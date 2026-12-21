// Типы ответов API /api/v1/ — зеркало api/schemas.py (docs/API.md).

export type Who = "group" | "teacher" | "room";
export type Week = "odd" | "even";
export type AnyWeek = "both" | Week;

export interface Me {
  email: string;
  name: string;
  version: string;
  permissions: string[];
}

export interface Semester {
  id: number;
  name: string;
  start_date: string;
  end_date: string | null;
  status: string;
  days: number[];
  pairs: number[];
  active_run_id: number | null;
  approved_variant_id: number | null;
}

export interface Variant {
  id: number;
  semester_id: number;
  name: string;
  status: "draft" | "approved";
  total: number | null;
  solver_status: string;
  created_at: string;
  run_id: number | null;
  changes: number | null;
  room_changes: number | null;
}

export interface Entity {
  id: string;
  name: string;
}

export interface Lesson {
  item_id: number;
  week: AnyWeek;
}

export interface GridEntry {
  discipline: string;
  teachers: string;
  groups: string;
  room: string;
  marks: string[];
  lessons: Lesson[];
  /** синхронный блок (английский по подгруппам); "" — не блок */
  block_id?: string;
  block?: string;
}

export interface GridRow {
  pair: number;
  time: string;
  cells: GridEntry[][];
}

export interface Grid {
  by: Who;
  key: string;
  name: string;
  week: Week;
  days: string[];
  rows: GridRow[];
}

/** Перенос одного занятия: откуда (day, pair) и куда; неделя — как у назначения. */
export interface Move {
  item_id: number;
  week: AnyWeek;
  day: number;
  pair: number;
  to_day: number;
  to_pair: number;
}

export interface Violation {
  code: string;
  message: string;
  /** где: «день-пара»; null — не привязано к клетке */
  slot: string | null;
  /** odd | even; null — обе недели */
  week: Week | null;
  items: number[];
}

export interface Prefs {
  teacher: { id: number; name: string };
  semester_id: number;
  /** «день-пара» → −2…+2; нет ключа — «всё равно» */
  prefs: Record<string, number>;
  odd_prefs: Record<string, number>;
  even_prefs: Record<string, number>;
}

type GapBound = { target: number; maximum: number; excess: number };
export type GapConsent =
  | { status: "revoked" | "missing" }
  | { status: "granted"; minutes: GapBound; day: GapBound; week: GapBound };

export interface CheckResult {
  departures: {
    teacher_id: string; name: string; week: number; day: number | null; slots: string[];
    rule: string; label: string; baseline: number; limit: number; actual: number;
    status: "allowed" | "blocked" | "granted" | "missing" | "revoked"; reason: string;
  }[];
  gaps: { consent?: GapConsent | null; name: string; week_number: number; parity: string; day: number; after_pair: number; before_pair: number; minutes: number; lunch_minutes: number; day_count: number; week_count: number }[];
  ok: boolean;
  hard: Violation[];
  warnings: Violation[];
  total: number;
  base_total: number;
  delta: number;
}

type GapCeiling = {minutes: number; per_day: number; per_week: number};
export interface TeacherRules {
  teacher_id: string;
  name: string;
  departments: string[];
  first_parity: "odd" | "even";
  final_week: number | null;
  forbidden: boolean;
  bounds: {rule: TeacherAllowance["rule"]; days: number[]; baseline: number; max_deviation: number; limit: number}[];
  visit_from_week: number | null;
  gap_rule: "teacher_gap_extension" | "teacher_gap_draft" | null;
  draft_maximum: GapCeiling | null;
  consent_ceiling: GapCeiling | null;
  protected: string[];
}

export interface TeacherAllowance {
  all_teachers?: boolean;
  group_id?: string;
  course?: number;
  exclude_teacher_ids?: string[];
  rule: "teacher_min_day" | "teacher_max_day" | "teacher_max_consec" | "teacher_min_visits" | "teacher_max_visits" | "teacher_gap_draft" | "teacher_gap_extension";
  minutes?: number;
  per_day?: number;
  per_week?: number;
  teacher_id: string | null;
  department: string | null;
  from_week: number;
  to_week: number | null;
  parity: Week | "both";
  day: number | null;
  deviation: number;
}

export interface Run {
  diagnosis?: {
    label?: string;
    proposals?: {rule: string; verification: "local" | "hypothesis"; text: string;
      allowance?: object; time_limit_s?: number}[];
  };
  teacher_allowances?: TeacherAllowance[];
  scenario_id?: number | null;
  scenario_revision?: number | null;
  solver_version?: string;
  created_at?: string;
  variant_scores: Record<string, number | null>;
  preset_id: number | null;
  seed: number;
  min_diff: number;
  workers: number;
  name_prefix: string;
  visit_allowance?: { teacher_id: string; from_week: number; minimum: number } | null;
  departures?: Record<string, { rule?: TeacherAllowance["rule"] | "teacher_gap_extension_minutes" | "teacher_gap_extension_day" | "teacher_gap_extension_week"; teacher_id: string; week: number; day: number | null; slots: string[]; actual: number; baseline: number }[]>;
  variants_requested: number;
  time_limit_s: number;
  id: number;
  semester_id: number;
  status: "queued" | "running" | "done" | "failed" | "cancelled";
  status_label: string;
  progress: { variant?: number; of?: number; stage?: string; objective?: number | null };
  message: string;
  variant_ids: number[];
  reference_variant_id: number | null;
  cancel_requested: boolean;
}

export interface Placement {
  week: string;
  day: number;
  pair: number;
  room: string;
  label: string;
}

export interface Change {
  item_id: string;
  discipline: string;
  groups: string[];
  teachers: string[];
  kind: string;
  before: Placement[];
  after: Placement[];
}

export interface Diff {
  variant_id: number;
  against_variant_id: number;
  moved: number;
  room_changed: number;
  affected_groups: string[];
  affected_teachers: string[];
  affected_rooms: string[];
  changes: Change[];
}

export type Optimization = { mode: "weighted" } | { mode: "lex"; lex_levels?: string[][] | null };

export interface Scenario {
  id: number;
  name: string;
  semester_id: number;
  parent_id: number | null;
  revision: number;
  source_changed: boolean;
  options: Pick<Run, "teacher_allowances" | "time_limit_s" | "visit_allowance" | "preset_id" | "reference_variant_id" | "name_prefix" | "seed" | "min_diff"> & {
    optimization?: Optimization | null;
    weight_overrides?: Record<string, number>;
    workers: number | null;
    variants: number;
  };
}

interface ProfilePreview {
  name: string;
  mode: "weighted" | "lex";
  weights: Record<string, number>;
  pref_cost: Record<string, number>;
  lex_levels: string[][];
}

export interface RunPreview {
  scope: {
    groups: {id:string; name:string; course:number}[];
    eligible_teacher_ids: string[][];
    first_parity: Week;
    final_week: number | null;
    pin_count: number;
    reference_name: string | null;
  } | null;
  effective: Scenario["options"] & { workers: number };
  requested_workers: number | null;
  supplied: string[];
  profile: ProfilePreview;
  builtin: ProfilePreview;
  base_mode: ProfilePreview["mode"];
  base_levels: string[][];
  effective_levels: string[][];
  slot_criteria: string[];
  base_weights: Record<string, number>;
  preset_weights: string[];
  preset_costs: string[];
  preset_levels: boolean;
  labels: Record<string, string>;
}

export interface ScenarioHistory extends Scenario {
  runs: Run[];
  changed_run_ids: number[];
}

export interface RoomRule {
  required_room_id: number | null;
  pavilion: boolean;
  pc_policy: "any" | "prefer_without" | "forbid";
  department: string;
}

export interface RoomCatalog {
  items: (RoomRule & {id: number; discipline: string; groups: string[]; inherited_department: string})[];
  rooms: {id: number; name: string; has_pc: boolean; active: boolean}[];
}
