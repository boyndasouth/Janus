/** Names for the generated API types (lib/api.ts, from apps/api/openapi.json). Aliases only:
 * every shape comes from the OpenAPI schema (`npm run gen:api`). */
import type { components, operations } from "./api";

type Schemas = components["schemas"];

export type ScanCreate = Schemas["ScanCreate"];
export type ScanCreated = Schemas["ScanCreated"];
export type ScanSummary = Schemas["ScanSummary"];
export type ScanPage = Schemas["ScanPage"];
export type ScanStatus = ScanSummary["status"];
export type QueueStatus = Schemas["QueueStatus"];
export type Cluster = Schemas["ClusterOut"];
export type Proposal = Schemas["ProposalOut"];
export type PatchEdit = Schemas["PatchEdit"];
export type Verification = Schemas["VerificationOut"];
export type Report = Schemas["Report"];
export type ReportResponse = Schemas["ReportResponse"];
export type ErrorBody = Schemas["ErrorBody"];

/** One live event: a union discriminated by `type`. */
export type ScanEvent =
  operations["scan_events_api_scans__scan_id__events_get"]["responses"][200]["content"]["application/json"];
export type ScanEventType = ScanEvent["type"];
export type EventOf<T extends ScanEventType> = Extract<ScanEvent, { type: T }>;
export type ReportIssue = Schemas["ReportIssue"];
export type ChecklistItem = Schemas["ChecklistItem"];
export type CompareResponse = Schemas["CompareResponse"];
export type ComparedFinding = Schemas["ComparedFinding"];
export type ComparedPage = Schemas["ComparedPage"];
export type FindingChanges = Schemas["FindingChanges"];
