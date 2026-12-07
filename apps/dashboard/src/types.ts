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
  max_pages: number;
  max_actions: number;
  max_experiments: number;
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

export interface JobWorkspace {
  job_id: string;
  job: AnalysisJob;
  discovery: {
    pages_visited: number;
    unique_state_hashes: string[];
    technologies: Array<{ name: string; confidence: string; score: number; evidence: string[] }>;
    pages: Array<{
      url: string;
      route_path: string;
      title: string;
      state_hash: string;
      controls: Array<{
        control_id: string;
        kind: string;
        name: string;
        selector: string;
        visible: boolean;
      }>;
    }>;
  } | null;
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
}
