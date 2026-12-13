export interface HealthStatus {
  status: string;
  app_name: string;
  environment: string;
  database: string;
}

export interface ScopePolicy {
  allowed_domains: string[];
  allowed_methods: string[];
  allow_local_benchmark: boolean;
  require_approval_for_destructive: boolean;
  exploration_mode?: "quick_scan" | "deep_scan" | "maximum_coverage";
  crawl_strategy?: "bfs" | "dfs" | "priority";
  max_pages: number;
  max_actions: number;
  max_depth?: number;
  max_requests?: number;
  max_duration_sec?: number;
  max_memory_mb?: number;
  worker_concurrency?: number;
  max_experiments: number;
  max_experiment_cost?: number;
}

export interface Project {
  id: string;
  name: string;
  target_url: string;
  description: string;
  scope_policy: ScopePolicy;
  created_at: string;
}

export interface AnalysisJob {
  id: string;
  project_id: string;
  status: string;
  current_node: string;
  actions_executed: number;
  experiments_executed: number;
  error_message: string | null;
  created_at: string;
}

export interface SystemMetrics {
  total_projects: number;
  total_jobs: number;
  jobs_by_status: Record<string, number>;
}

export interface IRState {
  state_id: string;
  label: string;
  route_path: string;
  is_initial: boolean;
  epistemic_status: string;
}

export interface IRTransition {
  transition_id: string;
  source_state: string;
  target_state: string;
  trigger_action: string;
  endpoint_signature: string | null;
  observed_count: number;
}

export interface IRRule {
  rule_id: string;
  name: string;
  category: string;
  description: string;
  predicate_expr: string;
  target_endpoint: string | null;
  epistemic_status: string;
  confidence_basis: string;
  evidence_refs: string[];
  falsified_hypotheses: string[];
}

export interface IRUnknown {
  unknown_id: string;
  area: string;
  description: string;
  reason: string;
  candidate_hypotheses: string[];
}

export interface BehavioralIR {
  project_id: string;
  job_id: string;
  target_url: string;
  states: IRState[];
  transitions: IRTransition[];
  entities: Array<{
    entity_id: string;
    name: string;
    fields: Array<{ name: string; field_type: string; required: boolean }>;
  }>;
  dependencies?: Array<{
    source_id: string;
    target_id: string;
    kind: string;
    description: string;
  }>;
  rules: IRRule[];
  unknowns: IRUnknown[];
}

export interface SCAREResult {
  rule_target: string;
  stopping_reason: string;
  initial_entropy: number;
  final_entropy: number;
  interactions_used: number;
  is_ambiguous: boolean;
  surviving_hypotheses: Array<{
    hypothesis_id: string;
    name: string;
    weight: number;
    confirmations: number;
  }>;
  falsified_hypotheses: Array<{
    hypothesis_id: string;
    name: string;
    contradictions: number;
  }>;
  experiment_history: Array<{
    outcome_id: string;
    entropy_before: number;
    entropy_after: number;
    status_code: number;
    experiment: { inputs: Record<string, unknown>; generated_by: string };
  }>;
}

export interface DiscoveredOrigin {
  origin: string;
  host: string;
  sample_urls: string[];
  source_pages: string[];
  relationship: string;
  category:
    | "internal_service"
    | "related_website"
    | "external_dependency"
    | "cdn"
    | "analytics_service"
    | "unknown_origin";
  authorized: boolean;
  approval_status: "authorized" | "pending_approval" | "rejected" | "blocked_policy";
  request_count: number;
}

export interface FrontierEntry {
  url: string;
  canonical_url: string;
  route_pattern: string;
  depth: number;
  priority: number;
  source_url: string;
  discovery_kind: string;
  status: string;
}

export interface PageFailureRecord {
  url: string;
  source_url: string;
  category: string;
  status_code: number | null;
  message: string;
  retryable: boolean;
  occurred_at: string;
}

export interface ExplorationTelemetry {
  mode: "quick_scan" | "deep_scan" | "maximum_coverage";
  strategy: "bfs" | "dfs" | "priority";
  discovered_urls_count: number;
  pages_explored_count: number;
  pending_queue_count: number;
  failed_pages_count: number;
  max_depth_reached: number;
  unique_states_count: number;
  unique_route_patterns_count: number;
  interactive_elements_count: number;
  actions_executed_count: number;
  requests_count: number;
  elapsed_seconds: number;
  memory_mb: number;
  worker_concurrency: number;
  experiment_cost: number;
  stop_reason: string;
}

export interface ApplicationGraphNode {
  node_id: string;
  node_type: string;
  label: string;
  epistemic_status: "observed" | "inferred" | "unresolved";
  evidence_refs: string[];
  metadata: Record<string, unknown>;
}

export interface ApplicationGraphEdge {
  edge_id: string;
  source_id: string;
  target_id: string;
  relationship: string;
  epistemic_status: "observed" | "inferred" | "unresolved";
  evidence_refs: string[];
}

export interface ApplicationRelationshipGraph {
  target_url: string;
  nodes: ApplicationGraphNode[];
  edges: ApplicationGraphEdge[];
}

export interface JobWorkspace {
  job_id: string;
  job: AnalysisJob;
  discovery: {
    target_url?: string;
    strategy?: string;
    pages_visited: number;
    actions_attempted?: number;
    unique_state_hashes: string[];
    skipped_out_of_scope?: string[];
    frontier?: FrontierEntry[];
    pending_frontier?: FrontierEntry[];
    discovered_origins?: DiscoveredOrigin[];
    failed_pages?: PageFailureRecord[];
    route_patterns?: Record<string, number>;
    telemetry?: ExplorationTelemetry | null;
    technologies: Array<{ name: string; confidence: string; score: number; evidence: string[] }>;
    pages: Array<{
      url: string;
      route_path: string;
      title: string;
      state_hash: string;
      http_status?: number | null;
      controls: Array<{
        control_id: string;
        kind: string;
        name: string;
        selector: string;
        visible: boolean;
      }>;
    }>;
  } | null;
  application_graph?: ApplicationRelationshipGraph | null;
  actions: Array<{
    action_id: string;
    action_type: string;
    element_identifier: string;
    input_value: unknown;
    execution_outcome: string;
    duration_ms: number;
    related_network_events: string[];
  }>;
  network_report: {
    events?: Array<{
      event_id: string;
      method: string;
      url: string;
      path: string;
      normalized_path: string;
      status_code: number;
      resource_type: string;
      request_body: unknown;
      response_body: unknown;
      latency_ms: number;
    }>;
    endpoints: Array<{
      endpoint_id: string;
      method: string;
      path_template: string;
      base_url?: string | null;
      query_params?: Record<string, string[]>;
      epistemic_status: string;
      observed_count: number;
      status_codes: number[];
      correlated_action_labels: string[];
    }>;
    dependencies: Array<{
      source_endpoint: string;
      target_endpoint: string;
      relationship: string;
      shared_field: string | null;
    }>;
    draft_openapi: Record<string, unknown>;
  } | null;
  behavioral_ir: BehavioralIR | null;
  scare_results: SCAREResult[];
  reconstruction: {
    project_dir: string;
    archive_path: string;
    static_scan_passed: boolean;
    static_scan_violations: string[];
  } | null;
  repair_summary: {
    stopped_reason: string;
    initial_report: {
      total_steps: number;
      passed_steps: number;
      match_rate: number;
      counterexamples: Array<{
        counterexample_id: string;
        method: string;
        path: string;
        mismatch_reason: string;
        original_status: number;
        reconstructed_status: number;
      }>;
    };
    final_report: {
      total_steps: number;
      passed_steps: number;
      match_rate: number;
      counterexamples: Array<{
        counterexample_id: string;
        method: string;
        path: string;
        mismatch_reason: string;
      }>;
    };
    attempts: Array<{
      iteration: number;
      match_rate_before: number;
      match_rate_after: number;
      patched_rules: string[];
      improved: boolean;
    }>;
  } | null;
  evidence: Array<{
    evidence_id: string;
    kind: string;
    epistemic_status: string;
    source_ref: string;
    payload_hash: string;
    redactions_applied: string[];
  }>;
  audit_logs: Array<{
    timestamp: string;
    actor: string;
    action: string;
    allowed: boolean;
    reason: string;
  }>;
  generated_files: string[];
  preview?: PreviewStatus | null;
}

export interface PreviewStatus {
  job_id: string;
  status: "stopped" | "starting" | "running" | "backend_only" | "failed";
  backend_url: string | null;
  docs_url: string | null;
  frontend_url: string | null;
  error: string | null;
  entities_count: number;
  endpoints_count: number;
  routes_count: number;
  architecture_map: Array<{
    layer: string;
    description: string;
    files: string[];
    live_url: string | null;
  }>;
}
