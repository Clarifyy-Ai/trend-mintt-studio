import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "../api/adapter";
import { Markdown, Screen } from "../components/common";

const MODELS = {
  openai: ["gpt-6.2-astra", "gpt-5-nano", "gpt-4.1-nano"],
  gemini: ["gemini-3.8-flash"],
} as const;

export function Welcome() {
  const nav = useNavigate();
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["product-status"], queryFn: () => api.product.status() });
  const [step, setStep] = useState(0);
  const [budget, setBudget] = useState("5000");
  const [mode, setMode] = useState("mock");
  const [brain, setBrain] = useState<"openai" | "gemini">("openai");
  const [model, setModel] = useState<string>(MODELS.openai[0]);
  const [apiKey, setApiKey] = useState("");
  const [note, setNote] = useState("");
  const save = useMutation({
    mutationFn: () => api.settings.save({
      settings: { TMI_BUDGET_INR: budget.trim() || "5000", TMI_PROVIDER_MODE: mode },
    }),
    onSuccess: () => setNote("Budget saved."),
  });
  const validate = useMutation({
    mutationFn: () => api.product.validateKey({ provider: brain, model, api_key: apiKey }),
    onSuccess: (result) => {
      setApiKey("");
      setNote(result.detail);
    },
  });
  const test = useMutation({ mutationFn: () => api.product.selfTest() });
  const finish = useMutation({
    mutationFn: () => api.product.complete(),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["product-status"] });
      nav("/");
    },
  });
  const checks = status.data?.checks ?? [];
  return (
    <Screen title="Welcome to Trend Mintt Studio" subtitle={`Version ${status.data?.version ?? ""}`}>
      <div className="card space-y-4">
        {status.data?.quarantined_database && (
          <p className="rounded border border-amber-500/40 bg-amber-500/10 p-3 text-sm" role="alert">
            The previous database could not be opened. It was kept at {status.data.quarantined_database} and was not deleted.
            A new empty database is in use. Backups, if you made any, are in the backups folder next to it.
          </p>
        )}
        {step === 0 && (
          <>
            <p>Trend Mintt Studio is a local desktop app for a Telugu documentary package: a long film, vertical shorts, thumbnails, metadata, a QC report, and a cost ledger. It also chats, edits documents, and can drive a browser or the desktop only after you approve each risky step.</p>
            <p>Everything runs on this computer. The window talks to 127.0.0.1 only. Projects and the database live in your local profile, not in the install folder.</p>
          </>
        )}
        {step === 1 && (
          <>
            <p>Five agents are created the first time the desk opens. They do not act on their own in the background.</p>
            <ul className="list-disc space-y-1 pl-5 text-sm">
              <li><b>Producer</b> plans the episode and refuses facts that were not retrieved in this run.</li>
              <li><b>Research</b> returns only search results. It does not add URLs from memory.</li>
              <li><b>Telugu script</b> drafts narration and marks sentences unverified unless a source from this run supports them.</li>
              <li><b>Picture</b> plans shots. Generated images are illustrations, not photographs.</li>
              <li><b>QC</b> checks duration, frame size, Telugu text, licences, and whether the package is allowed to be called publishable.</li>
            </ul>
            <p className="text-sm">A mock run is a systems test. It uses placeholder pictures and a tone, not a person speaking, and it is not something to publish.</p>
          </>
        )}
        {step === 2 && (
          <>
            <p>Paid calls stay closed until three things are true: provider mode is live, you grant that specific spend, and the amount fits the budget. Granting an approval does not by itself call an API. The call happens only when a job you already asked for runs.</p>
            <p>The agent will not type passwords, one-time codes, or card numbers. Browser tools ask you to type those into the page yourself. Terminal commands and file edits wait for your click. Mock mode does not open a paid network call.</p>
            <label className="block text-sm">Budget (INR)
              <input className="input mt-1" value={budget} onChange={(e) => setBudget(e.target.value)} inputMode="decimal" />
            </label>
            <label className="block text-sm">Provider mode
              <select className="input mt-1" value={mode} onChange={(e) => setMode(e.target.value)}>
                <option value="mock">Mock — offline samples, no spend</option>
                <option value="live">Live — real calls after you approve each spend</option>
              </select>
            </label>
          </>
        )}
        {step === 3 && (
          <>
            <p>Bring your own OpenAI or Gemini key. You pay that provider. The key is checked with one short test call, then stored in Windows Credential Manager or the OS keyring. It is not written into the repository or the guide. Leave this step if you only want mock mode.</p>
            <label className="block text-sm">Provider
              <select className="input mt-1" value={brain} onChange={(e) => {
                const next = e.target.value === "gemini" ? "gemini" : "openai";
                setBrain(next);
                setModel(MODELS[next][0]);
              }}>
                <option value="openai">OpenAI</option>
                <option value="gemini">Google Gemini</option>
              </select>
            </label>
            <label className="block text-sm">Model
              <select className="input mt-1" value={model} onChange={(e) => setModel(e.target.value)}>
                {MODELS[brain].map((id) => <option key={id} value={id}>{id}</option>)}
              </select>
            </label>
            <label className="block text-sm">API key
              <input className="input mt-1 font-mono" type="password" autoComplete="off" value={apiKey} onChange={(e) => setApiKey(e.target.value)} />
            </label>
            <button type="button" className="btn" onClick={() => validate.mutate()} disabled={validate.isPending || apiKey.length < 12}>Test and save key</button>
            <button type="button" className="btn" onClick={() => save.mutate()} disabled={save.isPending}>Save budget only</button>
            {note && <p className="text-sm" role="status">{note}</p>}
            {(save.error || validate.error) && <p className="text-sm" role="alert">{String(save.error || validate.error)}</p>}
          </>
        )}
        {step === 4 && (
          <>
            <ul className="space-y-1 text-sm">
              {checks.map((item) => (
                <li key={item.id}><b>{item.ok ? "OK" : item.required ? "Missing" : "Optional"}</b> — {item.label}. {item.detail}</li>
              ))}
            </ul>
            <button type="button" className="btn" onClick={() => test.mutate()} disabled={test.isPending}>Run a local test</button>
            {test.data && <p role="status" className="text-sm">{test.data.ok ? "Local test passed. No provider was called." : "The local test could not write the database. Check the data folder."}</p>}
            <p className="text-sm">Data folder: {status.data?.data_dir}</p>
            <div className="flex flex-wrap gap-2">
              <button type="button" className="btn-primary" onClick={() => finish.mutate()} disabled={finish.isPending}>Finish and open the desk</button>
              <button type="button" className="btn" onClick={() => finish.mutate()}>Skip for now</button>
            </div>
          </>
        )}
        <div className="flex gap-2">
          {step > 0 && <button type="button" className="btn" onClick={() => setStep((n) => n - 1)}>Back</button>}
          {step < 4 && <button type="button" className="btn-primary" onClick={() => setStep((n) => n + 1)}>Continue</button>}
        </div>
      </div>
    </Screen>
  );
}

export function Help() {
  const guide = useQuery({ queryKey: ["guide"], queryFn: () => api.product.guide() });
  return (
    <Screen title="Help" subtitle="What this app does, and what it will not do" actions={
      <button type="button" className="btn" onClick={() => void api.product.openLogs()}>Open logs folder</button>
    }>
      {guide.isLoading && <p>Loading the guide…</p>}
      {guide.error && <p role="alert">The guide could not be loaded.</p>}
      {guide.data && (
        <article className="card prose-sm max-w-3xl">
          <Markdown text={guide.data.markdown} />
        </article>
      )}
    </Screen>
  );
}
