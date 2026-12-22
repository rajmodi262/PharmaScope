import { useCallback, useEffect, useRef, useState } from "react";
import { Phone, PhoneOff, Wrench, ShieldCheck, ListChecks, MessageSquare } from "lucide-react";
import type Vapi from "@vapi-ai/web";
import { fetchVoice, setVoiceOutage, type VoiceCall, type VoiceDashboard } from "../api";
import Panel from "./Panel";

const PUBLIC_KEY = import.meta.env.VITE_VAPI_PUBLIC_KEY as string | undefined;
const ASSISTANT_ID = import.meta.env.VITE_VAPI_ASSISTANT_ID as string | undefined;

type State = "idle" | "connecting" | "live";
interface Line { role: string; text: string; final: boolean }

const OUTCOME_STYLE: Record<string, string> = {
  contained: "text-accent-emerald",
  "safety handoff": "text-accent-cyan",
  handoff: "text-accent-amber",
  incomplete: "text-accent-rose",
  "in progress": "text-slate-400",
};

const ratio = (a: number, b: number) => (b ? `${a} of ${b}` : "none yet");

export default function VoiceLine() {
  const [state, setState] = useState<State>("idle");
  const [lines, setLines] = useState<Line[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [board, setBoard] = useState<VoiceDashboard | null>(null);
  const [offline, setOffline] = useState<string | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const vapi = useRef<Vapi | null>(null);

  const refresh = useCallback(async () => {
    try {
      setBoard(await fetchVoice());
      setOffline(null);
    } catch (e) {
      setOffline(e instanceof Error ? e.message : "The voice API did not answer");
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = setInterval(refresh, 1500);
    return () => clearInterval(timer);
  }, [refresh]);
  useEffect(() => () => { void vapi.current?.stop(); }, []);

  const start = async () => {
    setError(null);
    setLines([]);
    setPicked(null);
    setState("connecting");
    try {
      if (!vapi.current) {
        const sdk = (await import("@vapi-ai/web")).default; // large, so only when needed
        // it is CommonJS: the dev server nests the class one level deeper than the build does
        const Client = (sdk as unknown as { default?: typeof sdk }).default ?? sdk;
        const v = new Client(PUBLIC_KEY!);
        v.on("call-start", () => setState("live"));
        v.on("call-end", () => setState("idle"));
        v.on("error", (e: unknown) => {
          // Daily reports the agent hanging up as an error
          if (/meeting has ended|ejected/i.test(JSON.stringify(e))) return setState("idle");
          console.error("Vapi error", e);
          setError(
            String((e as { type?: string })?.type).startsWith("microphone")
              ? "The browser blocked the microphone. Allow it for this site, then start again."
              : "The voice service reported an error. Details are in the browser console.",
          );
          setState("idle");
        });
        v.on("message", (m: { type?: string; role: string; transcript: string; transcriptType: string }) => {
          if (m.type !== "transcript") return;
          const line = { role: m.role, text: m.transcript, final: m.transcriptType === "final" };
          // a partial caption is replaced by the next one from the same speaker
          setLines((all) => {
            const last = all[all.length - 1];
            return [...(last && !last.final && last.role === line.role ? all.slice(0, -1) : all), line];
          });
        });
        vapi.current = v;
      }
      if (!(await vapi.current.start(ASSISTANT_ID!))) setState("idle");
    } catch (e) {
      console.error("Could not start the call", e);
      setError("Could not start the call. Check the microphone permission and the Vapi keys.");
      setState("idle");
    }
  };

  const toggleOutage = async () => {
    if (!board) return;
    try {
      await setVoiceOutage(!board.outage);
    } catch {
      setError("Could not change the outage switch.");
    }
    await refresh();
  };

  const m = board?.metrics;
  const call = board?.calls.find((c) => c.id === picked) ?? board?.calls[0];
  const ready = Boolean(PUBLIC_KEY && ASSISTANT_ID);

  return (
    <div className="space-y-5">
      <div>
        <div className="text-xs uppercase tracking-wider text-slate-500">Demonstration line</div>
        <h1 className="text-3xl font-bold tracking-tight">Trial Information Line</h1>
        <p className="text-sm text-slate-400 mt-2 max-w-2xl">
          Ask by voice for recruiting trials of a drug. The agent reads the drug name back, searches
          ClinicalTrials.gov, and passes side effects and medical questions to a human queue. Use
          made-up callers only.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        {state === "idle" ? (
          <button
            onClick={start}
            disabled={!ready}
            className="flex items-center gap-2 rounded-xl bg-accent-cyan px-5 py-2.5 text-sm font-semibold text-ink-950 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <Phone className="w-4 h-4" /> Start call
          </button>
        ) : (
          <button
            onClick={() => void vapi.current?.stop()}
            className="flex items-center gap-2 rounded-xl bg-accent-rose px-5 py-2.5 text-sm font-semibold text-ink-950"
          >
            <PhoneOff className="w-4 h-4" /> End call
          </button>
        )}
        <span role="status" className="text-sm text-slate-400">
          {state === "live" ? "On the call" : state === "connecting" ? "Connecting…" : ""}
        </span>
        <button
          role="switch"
          aria-checked={board?.outage ?? false}
          disabled={!board}
          onClick={toggleOutage}
          className={`ml-auto rounded-lg border px-3 py-2 text-xs transition ${
            board?.outage ? "border-accent-amber text-accent-amber" : "border-slate-700/70 text-slate-300"
          }`}
        >
          Simulate API outage: {board?.outage ? "on" : "off"}
        </button>
      </div>

      {!ready && (
        <p className="text-sm text-accent-amber">
          Calls are off until VITE_VAPI_PUBLIC_KEY and VITE_VAPI_ASSISTANT_ID are set in frontend/.env.local.
        </p>
      )}
      {(error || offline) && (
        <p role="alert" className="text-sm text-accent-rose">
          {error ?? `Call log unavailable. ${offline}`}
        </p>
      )}

      <div className="glass p-5">
        <div className="text-xs text-slate-500 mb-3">Scripted test calls only. Not real callers.</div>
        <dl className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4">
          {[
            ["Calls", m ? String(m.calls) : "…"],
            ["Contained", m ? ratio(m.contained, m.containable) : "…"],
            ["Safety handoffs", m ? String(m.safety_handoffs) : "…"],
            ["Average length", m ? (m.avg_seconds === null ? "none yet" : `${m.avg_seconds} s`) : "…"],
            ["Tool errors", m ? ratio(m.tool_errors, m.tool_calls) : "…"],
            ["Numbers matched", m ? ratio(m.numbers_matched, m.numbers_checked) : "…"],
          ].map(([label, value]) => (
            <div key={label}>
              <dt className="text-xs text-slate-400">{label}</dt>
              <dd className="text-xl font-bold text-white mt-1">{value}</dd>
            </div>
          ))}
        </dl>
      </div>

      <div className="grid lg:grid-cols-2 gap-4 items-start">
        <Panel title="Live captions" subtitle="Not saved by PharmaScope" icon={<MessageSquare className="w-4 h-4" />}>
          <div className="space-y-2 max-h-80 overflow-y-auto text-sm">
            {lines.length === 0 && <p className="text-slate-500">Captions appear here during a call.</p>}
            {lines.map((l, i) => (
              <p key={i} className={l.final ? "text-slate-200" : "text-slate-500"}>
                <span className="text-slate-500">{l.role === "user" ? "Caller" : "Agent"}: </span>{l.text}
              </p>
            ))}
          </div>
        </Panel>

        <Panel
          title="What the agent did"
          subtitle={call ? `Call ${call.id.slice(0, 8)}` : undefined}
          icon={<Wrench className="w-4 h-4" />}
        >
          {call ? <CallDetail call={call} /> : <p className="text-sm text-slate-500">No calls yet.</p>}
        </Panel>
      </div>

      {board && board.calls.length > 1 && (
        <Panel title="Recent calls" icon={<ListChecks className="w-4 h-4" />}>
          <ul className="divide-y divide-slate-800">
            {board.calls.map((c) => (
              <li key={c.id}>
                <button
                  onClick={() => setPicked(c.id)}
                  aria-pressed={c.id === call?.id}
                  className={`w-full flex justify-between gap-3 py-2 px-2 text-left text-sm rounded ${c.id === call?.id ? "bg-ink-800/60" : ""}`}
                >
                  <span className="text-slate-400">{c.id.slice(0, 8)}</span>
                  <span className={OUTCOME_STYLE[c.outcome]}>{c.outcome}</span>
                  <span className="text-slate-400">{c.seconds === null ? "" : `${Math.round(c.seconds)} s`}</span>
                </button>
              </li>
            ))}
          </ul>
        </Panel>
      )}
    </div>
  );
}

function CallDetail({ call }: { call: VoiceCall }) {
  const { truth } = call;
  return (
    <div className="space-y-4 text-sm">
      <p>
        <span className="text-slate-400">Outcome: </span>
        <span className={`font-semibold ${OUTCOME_STYLE[call.outcome]}`}>{call.outcome}</span>
        {call.seconds !== null && <span className="text-slate-400"> after {Math.round(call.seconds)} s</span>}
      </p>
      <ol className="space-y-3">
        {call.tools.map((t, i) => (
          <li key={i} className="border-l-2 border-slate-700 pl-3">
            <div className="flex justify-between gap-2">
              <span className={t.ok ? "text-white" : "text-accent-rose"}>{t.name}: {t.detail}</span>
              <span className="text-slate-500 shrink-0">{t.ms} ms</span>
            </div>
            <p className="text-xs text-slate-400 mt-1 break-words">{t.text}</p>
          </li>
        ))}
        {call.tools.length === 0 && <li className="text-slate-500">No tool was used.</li>}
      </ol>
      {call.ended_reason !== null && (
        <div className="flex gap-2 rounded-lg bg-ink-800/50 p-3">
          <ShieldCheck className="w-4 h-4 text-accent-cyan shrink-0 mt-0.5" />
          <div>
            {!truth ? "Truth check: no agent speech was received."
              : truth.checked === 0 ? "Truth check: the agent spoke no numbers."
              : `Truth check: ${truth.matched} of ${truth.checked} spoken numbers match the source.`}
            {truth?.misses.map((w, i) => (
              <p key={i} className="text-accent-rose text-xs mt-1">Not in the source: "{w}"</p>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
