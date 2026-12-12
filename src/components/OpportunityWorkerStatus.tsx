import ExternalLinkIcon from "./ExternalLinkIcon";
import { safeExternalUrl } from "../lib/opportunities";

type RegionalSearch = {
  queries_attempted?: number;
  queries_succeeded?: number;
  fallback_queries_attempted?: number;
  fallback_queries_with_results?: number;
  instagram_coverage_incomplete?: boolean;
  warning?: string;
  unapproved_source_count?: number;
  unapproved_sources?: { url: string; title: string; reason: string }[];
};

type Discovery = {
  discovery_sources: number;
  discovery_event_urls: number;
  discovery_verified_candidates: number;
  discovery_verified_public_forms?: number;
  discovery_unconfirmed_leads: number;
  optional_source_failures?: string[];
  rejected_organizers?: string[];
  regional_search?: RegionalSearch;
  calendar?: {
    calendar_sources: number;
    calendar_event_pages_inspected: number;
    calendar_form_pairs: number;
  };
};

type RunSummary = {
  failed?: boolean;
  counts?: Record<string, number>;
  issues?: string[];
  discovery?: Discovery;
};

type WorkerRun = {
  id: string;
  started_at: string;
  finished_at: string | null;
  summary: RunSummary | null;
};

export type OpportunityResearchStatus = {
  enabled: boolean;
  worker_configured: boolean;
  runs: WorkerRun[];
  audit: {
    id: number;
    opportunity_id: string | null;
    title: string | null;
    created_at: string;
    action: string;
    reason: string;
    evidence?: { source_url?: string; excerpt?: string };
  }[];
};

type Props = {
  research: OpportunityResearchStatus;
  opportunities: { published_at?: string | null }[];
  decisions: number;
  leads: number;
  busy: boolean;
  refreshing: boolean;
  onToggle: () => void;
  onRefresh: () => void;
  onReviewListings: () => void;
};

const dateFormat = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
  timeZone: "America/New_York",
  timeZoneName: "short",
});

const workflowUrl = "https://github.com/abbruscatoda/behind-the-booth/actions/workflows/opportunity-research.yml";
const actionStyle = "inline-flex min-h-11 items-center font-semibold text-[#07472B] underline underline-offset-4 disabled:opacity-50";

export default function OpportunityWorkerStatus({
  research, opportunities, decisions, leads, busy, refreshing, onToggle, onRefresh, onReviewListings,
}: Props) {
  const run = research.runs[0];
  const summary = run?.summary;
  const discovery = summary?.discovery;
  const regional = discovery?.regional_search;
  const sourceFailures = discovery?.optional_source_failures ?? [];
  const rejectedOrganizers = discovery?.rejected_organizers ?? [];
  const runTime = run?.finished_at ?? run?.started_at;
  const runLabel = !run ? "No runs recorded" : !run.finished_at ? "Last run started" : summary?.failed ? "Last run ended with errors" : "Last run finished";
  const start = run ? Date.parse(run.started_at) : NaN;
  const finish = run?.finished_at ? Date.parse(run.finished_at) : NaN;
  // Publication timestamps distinguish new listings from rechecks in legacy run summaries.
  const newlyPublished = opportunities.filter(({ published_at }) => {
    const published = published_at ? Date.parse(published_at) : NaN;
    return published >= start && published <= finish;
  }).length;
  const coverageNotes: string[] = [];
  if (regional?.warning) {
    coverageNotes.push(regional.queries_succeeded ? "Regional web search found no usable leads." : "Regional web search was unavailable.");
  } else if (regional?.instagram_coverage_incomplete) {
    coverageNotes.push("Instagram search found no usable posts.");
  }
  if (sourceFailures.length) {
    coverageNotes.push(`${sourceFailures.length} organizer ${sourceFailures.length === 1 ? "source was" : "sources were"} unavailable.`);
  }
  if (rejectedOrganizers.length) {
    coverageNotes.push(`${rejectedOrganizers.length} organizer ${rejectedOrganizers.length === 1 ? "source was" : "sources were"} rejected. Other sources were processed.`);
  }

  return (
    <section aria-labelledby="opportunity-worker-heading" className="mt-8 border border-[#252521]/20 bg-[#E9E7DA] p-5 sm:p-6">
      <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id="opportunity-worker-heading" className="font-serif text-2xl font-bold">Automatic verification</h2>
        <p className="text-sm font-semibold text-[#55554E]">
          {research.enabled ? research.worker_configured ? "On" : "Setup required" : "Paused"}
        </p>
      </header>
      <p role="status" className={`mt-2 text-sm ${summary?.failed ? "font-semibold text-[#7B3C29]" : "text-[#55554E]"}`}>
        {runLabel}{runTime && <> · <time dateTime={runTime}>{dateFormat.format(new Date(runTime))}</time></>}
      </p>
      {summary?.failed && <a href={workflowUrl} className={`${actionStyle} text-sm`}>View GitHub Actions runs</a>}
      {run?.finished_at && summary?.counts && (
        <dl className="mt-4 grid grid-cols-2 gap-3">
          <div className="border border-[#252521]/15 bg-[#FFFCF6]/55 p-3">
            <dt className="text-sm text-[#55554E]">Published during run</dt>
            <dd className="mt-1 text-xl font-bold tabular-nums text-[#07472B]">{newlyPublished}</dd>
          </div>
          <div className="border border-[#252521]/15 bg-[#FFFCF6]/55 p-3">
            <dt className="text-sm text-[#55554E]">Marked closed</dt>
            <dd className="mt-1 text-xl font-bold tabular-nums">{summary.counts.closed ?? 0}</dd>
          </div>
        </dl>
      )}
      <div className="mt-3 flex flex-wrap gap-x-5 text-sm">
        {decisions > 0 && (
          <a className={actionStyle} href="#opportunity-review" onClick={onReviewListings}>
            {decisions} {decisions === 1 ? "listing needs" : "listings need"} your decision
          </a>
        )}
        {leads > 0 && (
          <a className={actionStyle} href="#opportunity-leads">
            {leads} application {leads === 1 ? "lead" : "leads"} to review
          </a>
        )}
        {decisions === 0 && leads === 0 && <p className="py-2 text-[#55554E]">Nothing needs your review.</p>}
      </div>
      {coverageNotes.length > 0 && (
        <p className="mt-2 border-l-2 border-[#AD573B] pl-3 text-sm leading-relaxed text-[#55554E]">
          <strong className="text-[#7B3C29]">Limited search coverage.</strong> {coverageNotes.join(" ")}
        </p>
      )}
      <div className="mt-3 flex flex-wrap gap-x-5 border-t border-[#252521]/15 text-sm">
        <button type="button" className={actionStyle} disabled={busy || refreshing} onClick={onRefresh}>
          {refreshing ? "Refreshing…" : "Refresh status"}
        </button>
        <button type="button" className={actionStyle} disabled={busy || refreshing} onClick={onToggle}>
          {research.enabled ? "Pause updates" : "Enable updates"}
        </button>
      </div>
      {summary && (
        <details className="text-sm text-[#55554E]">
          <summary className="min-h-11 cursor-pointer py-3 font-semibold text-[#07472B]">Run details</summary>
          <div className="space-y-3 pb-1">
            {!!summary.issues?.length && (
              <ul className="list-disc space-y-1 pl-5">{summary.issues.map((issue, index) => <li key={index}>{issue}</li>)}</ul>
            )}
            {discovery && (
              <ul className="list-disc space-y-1 pl-5">
                <li>{discovery.discovery_sources} official sources checked and {discovery.discovery_event_urls} dated Eventeny pages found.</li>
                <li>{discovery.discovery_verified_candidates} candidates verified by Triangle discovery ({discovery.discovery_verified_public_forms ?? 0} public forms) and {discovery.discovery_unconfirmed_leads} research leads.</li>
                {discovery.calendar && (
                  <li>{discovery.calendar.calendar_event_pages_inspected} event pages inspected across {discovery.calendar.calendar_sources} calendars, with {discovery.calendar.calendar_form_pairs} linked applications.</li>
                )}
                {regional && (
                  <li>{regional.queries_succeeded ?? 0} of {regional.queries_attempted ?? 0} regional searches completed. {regional.fallback_queries_with_results ?? 0} of {regional.fallback_queries_attempted ?? 0} fallback searches yielded results.</li>
                )}
              </ul>
            )}
            {sourceFailures.length > 0 && (
              <div>
                <h3 className="font-semibold">Unavailable sources</h3>
                <ul className="mt-1 list-disc space-y-1 pl-5">{sourceFailures.map(source => <li key={source}>{source}</li>)}</ul>
              </div>
            )}
            {rejectedOrganizers.length > 0 && (
              <div>
                <h3 className="font-semibold">Rejected sources</h3>
                <ul className="mt-1 list-disc space-y-1 pl-5">{rejectedOrganizers.map((organizer, index) => <li key={index}>{organizer}</li>)}</ul>
              </div>
            )}
            {!!regional?.unapproved_sources?.length && (
              <div>
                <h3 className="font-semibold">Sources to investigate ({regional.unapproved_sources.length} of {regional.unapproved_source_count ?? regional.unapproved_sources.length})</h3>
                <ul className="mt-1 list-disc space-y-2 pl-5">{regional.unapproved_sources.map(source => {
                  const href = safeExternalUrl(source.url);
                  return (
                    <li key={source.url}>
                      {href ? <a href={href} target="_blank" rel="noopener noreferrer" className="font-semibold text-[#07472B] underline">{source.title} <ExternalLinkIcon /></a> : source.title}
                      <p className="mt-1">{source.reason}</p>
                    </li>
                  );
                })}</ul>
              </div>
            )}
            {summary.counts && Object.keys(summary.counts).length > 0 && (
              <div>
                <h3 className="font-semibold">Worker counts</h3>
                <dl className="mt-1 grid gap-x-6 gap-y-1 sm:grid-cols-2">
                  {Object.entries(summary.counts).map(([key, value]) => (
                    <div key={key} className="flex justify-between gap-3">
                      <dt>{key === "publish" ? "Publish and reverify actions" : key.replaceAll("_", " ")}</dt>
                      <dd className="tabular-nums">{value}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            )}
          </div>
        </details>
      )}
    </section>
  );
}
