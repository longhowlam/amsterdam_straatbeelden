import type { BootstrapPayload, PromptSearchResult } from "../types";

const API_BASE = (import.meta.env.VITE_API_BASE || "").replace(/\/$/, "");

export async function fetchBootstrap(): Promise<BootstrapPayload> {
  const resp = await fetch(`${API_BASE}/api/bootstrap`);
  if (!resp.ok) {
    throw new Error(`Kon basisdata niet laden (HTTP ${resp.status}).`);
  }
  return (await resp.json()) as BootstrapPayload;
}

export async function searchByPrompt(
  prompt: string,
  useTemplate: boolean
): Promise<PromptSearchResult> {
  const resp = await fetch(`${API_BASE}/api/search`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ prompt, use_template: useTemplate }),
  });

  if (!resp.ok) {
    let detail = `Zoekfout (HTTP ${resp.status})`;
    try {
      const errBody = (await resp.json()) as { detail?: string };
      if (errBody.detail) detail = errBody.detail;
    } catch {
      // negeer parse-fout
    }
    throw new Error(detail);
  }
  return (await resp.json()) as PromptSearchResult;
}
