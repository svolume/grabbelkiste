export interface AuthStatus {
  auth_enabled: boolean;
  setup_required: boolean;
  authenticated: boolean;
  username: string | null;
}

export type Category = "pc" | "console" | "retro";

export interface PlatformInput {
  name: string;
  category: Category;
  folder_aliases: string[];
  extensions: string[];
}

export interface Platform extends PlatformInput {
  id: number;
  slug: string;
  builtin: boolean;
}

export interface RootFolder {
  id: number;
  path: string;
  platform_id: number | null;
  accessible: boolean;
  writable: boolean;
  free_bytes: number | null;
  total_bytes: number | null;
  last_scanned_at: string | null;
  unit_count: number;
  /** Relative to `path`. */
  inbox: string | null;
  inbox_sort: boolean;
  inbox_mode: InboxMode;
}

/** How files leave the inbox. With "link" and "copy" they stay there as well. */
export type InboxMode = "move" | "link" | "copy";

export interface Task {
  id: number;
  kind: "scan" | "covers" | "metadata" | "plan" | "files" | "empty_trash" | "duplicates"
    | "verify";
  subject: string;
  status: "queued" | "running" | "done" | "failed" | "cancelled";
  phase: "listing" | "detecting" | "saving" | "covers" | "matching" | "planning" | "moving" | "copying" | "deleting"
    | "sampling" | "reading" | "completing" | null;
  progress: number;
  /** Counts; which ones depends on the kind. */
  result: Record<string, number> | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export type ExtraKind = "manual" | "soundtrack" | "artbook" | "wallpaper" | "video" | "other";

export interface Unit {
  id: number;
  root_folder_id: number;
  path: string;
  kind: "single" | "disc_image" | "multi_disc" | "archive_parts" | "installer" | "folder";
  platform_id: number | null;
  title: string;
  role: "base" | "update" | "patch" | "dlc" | "extra";
  /** What sort of extra; only for role "extra". */
  extra_kind: ExtraKind | null;
  version: string | null;
  from_version: string | null;
  year: number | null;
  regions: string[];
  languages: string[];
  game_title: string;
  edition: string | null;
  external_id: string | null;
  tags: string[];
  issues: ("missing_files" | "missing_parts" | "missing_discs")[];
  review: ("no_base" | "game_guessed" | "title_unclear" | "platform_unknown")[];
  ignored: boolean;
  missing: boolean;
  outdated: boolean;
  keep: boolean;
  chain_position: number | null;
  release_id: number | null;
  file_count: number;
  size: number;
  /** How it compares to the DAT files; null if not checked. */
  dump: Dump | null;
}

export interface UnitDetail extends Unit {
  dump_names: string[];
  files: { path: string; size: number }[];
}

export interface ListedUnit extends Unit {
  in_library: boolean;
  on_wishlist: boolean;
}

export interface UnitPage {
  total: number;
  ready: number;
  items: ListedUnit[];
}

export interface UnitFilter {
  state: "pending" | "imported" | "ignored";
  search: string;
  platform: number | "none" | null;
  needs_review: boolean;
  outdated: boolean;
  inbox: boolean;
}

export type Selection = { ids: number[] } | { filter: UnitFilter };

export interface UnitChanges {
  game_title?: string;
  platform_id?: number;
  role?: Unit["role"];
  extra_kind?: ExtraKind;
  version?: string | null;
  from_version?: string | null;
  year?: number | null;
  regions?: string[];
  languages?: string[];
  edition?: string | null;
}

export interface ImportResult {
  imported: number;
  /** Of those, how many lie in an inbox, and whether they are being sorted in now. */
  unsorted: number;
  sorting: boolean;
  skipped: Partial<Record<"platform_unknown" | "game_ambiguous" | "release_ambiguous", number>>;
}

export interface DirectoryListing {
  path: string;
  parent: string | null;
  directories: string[];
}

export type ReleaseStatus = "available" | "incomplete" | "wanted";

export interface GameListItem {
  id: number;
  title: string;
  year: number | null;
  cover: string | null;
  releases: { platform_id: number; status: ReleaseStatus }[];
}

export interface GamePage {
  total: number;
  items: GameListItem[];
}

export type VersionRule = "latest" | "chain";

export interface Release {
  id: number;
  platform_id: number;
  regions: string[];
  edition: string | null;
  wanted: boolean;
  status: ReleaseStatus;
  /** As chosen; null leaves it to the files, which say `automatic_rule`. */
  version_rule: VersionRule | null;
  automatic_rule: VersionRule;
  version: string | null;
  gaps: string[];
  units: Unit[];
}

export interface GameMetadata {
  title: string;
  year: number | null;
  description: string | null;
  genres: string[];
  alt_titles: string[];
}

export interface GameDetail extends GameMetadata {
  id: number;
  collections: string[];
  cover: string | null;
  match: "auto" | "manual" | "unsure" | "none" | "off" | null;
  igdb_name: string | null;
  igdb_url: string | null;
  tgdb_name: string | null;
  tgdb_url: string | null;
  releases: Release[];
}

export interface IgdbSettings {
  configured: boolean;
  client_id: string;
  auto: boolean;
}

export interface TgdbSettings {
  configured: boolean;
  auto: boolean;
  /** Requests left this month, as last told. */
  allowance: number | null;
}

export type MetadataSource = "igdb" | "tgdb";

export interface Candidate {
  id: number;
  source: MetadataSource;
  name: string;
  year: number | null;
  /** Slugs of the platforms both sides know. */
  platforms: string[];
  cover_url: string | null;
  /** From 0 to 1. */
  score: number;
}

export interface MatchCounts {
  waiting: number;
  matched: number;
  unsure: number;
  none: number;
  off: number;
  /** Games with an entry of TheGamesDB. */
  completed: number;
  /** Games TheGamesDB has not been asked about yet, but could help with. */
  to_complete: number;
}

export interface OpenMatch {
  game_id: number;
  title: string;
  year: number | null;
  cover: string | null;
  platform_ids: number[];
  candidates: Candidate[];
}

/** What a lookup of one title would find at IGDB, and which entry it would take. */
export interface IgdbTestResult {
  candidates: Candidate[];
  chosen: number | null;
}

export type NamingGroup = "pc" | "console" | "disc" | "retro";

export interface Template {
  folder: string;
  file: string;
}

export interface Naming {
  fields: ("platform" | "title" | "year" | "region" | "version" | "edition" | "role" | "name")[];
  /** Ready-made folder templates, by what comes first. */
  orders: Record<"game" | "platform", Record<NamingGroup, string>>;
  defaults: Record<NamingGroup, Template>;
  templates: Record<NamingGroup, Template>;
  examples: Record<NamingGroup, string>;
}

type MoveState = "planned" | "blocked" | "skipped" | "moving" | "done" | "failed" | "undone" | "purged";

export interface FileMove {
  id: number;
  title: string;
  size: number;
  root_folder_id: number;
  /** Pairs of old and new path, the main file first. */
  files: [string, string][];
  companions: [string, string][];
  mode: InboxMode;
  state: MoveState;
  problem:
    | "target_taken" | "same_there" | "changed_on_disk" | "regrouped" | "contains_others"
    | "no_permission" | "not_writable" | "other_disk" | "file_gone" | "name_too_long"
    | "disk_full" | "is_link" | "file_failed" | "twin_gone" | "no_links" | null;
}

export interface Operation {
  id: number;
  kind: "organize" | "trash" | "restore" | "undo";
  state: "draft" | "running" | "done";
  created_at: string;
  finished_at: string | null;
  counts: Partial<Record<MoveState, number>>;
  size: number;
}

export interface MovePage {
  operation: Operation | null;
  total: number;
  items: FileMove[];
}

export interface TrashPage {
  total: number;
  size: number;
  items: (FileMove & { operation_id: number; trashed_at: string | null })[];
}

export interface DuplicateGroup {
  key: string;
  size: number;
  /** The copies are filed as different things. */
  differs: boolean;
  /** The one that is suggested to stay comes first. */
  copies: {
    unit_id: number;
    root_folder: string;
    path: string;
    game_title: string;
    platform_id: number | null;
    role: Unit["role"];
    in_library: boolean;
  }[];
}

export type Dump = "good" | "bad" | "partial" | "unknown" | "damaged" | "unsupported";

export interface Dat {
  id: number;
  name: string;
  version: string | null;
  platform_id: number | null;
  imported_at: string;
  games: number;
}

export interface AddedDats {
  added: string[];
  skipped: number;
  without_platform: number;
}

export interface DumpSummary {
  platform_id: number;
  counts: Partial<Record<Dump | "open", number>>;
  misnamed: number;
  titles: number;
  present: number;
}

export interface VerifiedUnits {
  total: number;
  items: {
    id: number;
    root_folder: string;
    path: string;
    game_title: string;
    role: Unit["role"];
    dump: Dump;
    dump_names: string[];
    misnamed: boolean;
  }[];
}

export interface MissingTitles {
  total: number;
  regions: string[];
  items: { title: string; regions: string[]; dumps: string[]; wanted: boolean }[];
}

export interface Duplicates {
  open: number;
  total: number;
  differing: number;
  size: number;
  folders: { root_folder_id: number; path: string; count: number }[];
  items: DuplicateGroup[];
}

export interface SystemStatus {
  version: string;
  problems: {
    code:
      | "backup_failed" | "notify_failed" | "inbox_unreachable" | "root_unreachable" | "scan_failed" | "partly_unreadable" | "disk_low"
      | "igdb_credentials" | "igdb_unreachable" | "igdb_failed"
      | "tgdb_credentials" | "tgdb_unreachable" | "tgdb_failed" | "tgdb_allowance" | "internal_error";
    subject: string;
  }[];
  api_key: boolean;
}

export interface Inbox {
  root_folder_id: number;
  path: string;
  accessible: boolean;
  writable: boolean;
  sort: boolean;
  mode: InboxMode;
  /** Files that stay although they are sorted in. */
  kept: number;
  /** Still being copied. */
  waiting: string[];
  pending: number;
  unsorted: number;
}

export type NotificationEvent = "inbox" | "problem" | "task";

export interface NotificationSettings {
  targets: { id: string; service: string; address: string }[];
  events: NotificationEvent[];
}

export interface Collection {
  name: string;
  count: number;
  covers: string[];
}

export interface Statistics {
  games: number;
  /** Of releases, not games. */
  statuses: Record<ReleaseStatus, number>;
  files: number;
  size: number;
  outdated_size: number;
  import_size: number;
  trash_size: number;
  platforms: { platform_id: number; games: number; files: number; size: number }[];
}

export interface Backup {
  name: string;
  /** Null for a file somebody else put there. */
  kind: "daily" | "manual" | "update" | "restore" | null;
  created_at: string;
  size: number;
}

export interface Facets {
  collections: string[];
  genres: string[];
  regions: string[];
  languages: string[];
}

export interface Wish {
  release_id: number;
  game_id: number;
  title: string;
  year: number | null;
  cover: string | null;
  platform_id: number;
  created_at: string;
}

/** `code` is the backend's machine-readable error, translated in i18n.tsx. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(code);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method,
      headers:
        body === undefined || body instanceof Blob
          ? undefined
          : { "Content-Type": "application/json" },
      body: body === undefined || body instanceof Blob ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network");
  }
  if (!response.ok) {
    const detail = await response.json().then(
      (json) => json.detail,
      () => null,
    );
    // FastAPI's own validation errors are a list, not a code.
    throw new ApiError(response.status, typeof detail === "string" ? detail : "invalid_input");
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

export const api = {
  get: <T,>(path: string) => request<T>("GET", path),
  post: <T = void,>(path: string, body?: unknown) => request<T>("POST", path, body),
  put: <T = void,>(path: string, body: unknown) => request<T>("PUT", path, body),
  patch: (path: string, body: unknown) => request<void>("PATCH", path, body),
  delete: (path: string) => request<void>("DELETE", path),
};
