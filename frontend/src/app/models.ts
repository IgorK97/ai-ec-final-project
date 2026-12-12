export interface Health {
  ok: boolean;
  model_key: boolean;
  mcp: { ok: boolean; tools?: string[]; error?: string };
  max_steps: number;
  ready: boolean;
}

export interface Example {
  id: string;
  group: string;
  kind: string;
  title: string;
  description: string;
  task: string;
}

export interface HistoryItem {
  id: string;
  folder?: string;
  task: string;
  created_at: string;
  status: string;
  ticket_created: boolean;
  stop: string | null;
  steps: number | null;
  kind: string | null;
}

export type ToolArgs = Record<string, unknown>;

export interface ToolResult {
  ok?: boolean;
  error?: string;
  note?: string;
  answer?: string;
  status?: string;
  equipment_id?: string;
  location?: string;
  last_service?: string;
  conflict_with_docs?: string;
  ticket_id?: string;
  cancelled?: boolean;
  found?: boolean;
  name?: string;
  sources?: { doc_id: string; title?: string; section?: string; excerpt?: string; score?: number }[];
  [key: string]: unknown;
}

export interface Ev {
  kind: string;
  ts: string;
  i?: number;
  step?: number;
  max_steps?: number;
  name?: string;
  args?: ToolArgs;
  why?: string;
  text?: string;
  error?: string;
  approved?: boolean;
  info?: boolean;
  result?: ToolResult;
  visible?: string[];
  tools?: string[];
  status?: string;
}

export interface Pending {
  name: string;
  args: ToolArgs;
  why?: string;
  step?: number;
}

export interface Stats {
  steps: number;
  max_steps: number;
  tools: string[];
  confirmations: number;
  tokens: number;
  stop: string;
  rejected?: number;
}

export interface Situation {
  kind: string;
  known_codes: string[];
  // unknown_codes: string[];
  // control_request: boolean;
  // no_ticket: boolean;
}

export interface TicketPayload {
  created: boolean;
  ticket_id?: string;
  equipment_id?: string;
  problem?: string;
  priority?: string;
  reason?: string;
  created_at?: string;
  refusal?: { reason: string };
}

export interface RunView {
  id: string;
  folder?: string;
  task: string;
  status: 'running' | 'awaiting_confirm' | 'done' | 'error';
  events: Ev[];
  answer: string | null;
  stats: Stats;
  pending: Pending | null;
  ticket: Record<string, unknown> | null;
  refused: { reason: string } | null;
  situation: Situation | null;
  error?: string | null;
}

export interface StepGroup {
  step: number;
  items: Ev[];
}
