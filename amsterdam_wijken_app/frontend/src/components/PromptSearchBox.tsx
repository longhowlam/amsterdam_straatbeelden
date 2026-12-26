import React, { useState } from "react";
import type { PromptSearchResult } from "../types";

const EXAMPLE_PROMPTS = [
  "een brug over een gracht",
  "gezellige terrasjes",
  "tram in de straat",
  "speeltuin",
  "graffiti",
  "zonnepanelen",
];

interface PromptSearchBoxProps {
  activePromptResult: PromptSearchResult | null;
  loading: boolean;
  error: string | null;
  onSearch: (prompt: string, useTemplate: boolean) => void;
  onClear: () => void;
}

export const PromptSearchBox: React.FC<PromptSearchBoxProps> = ({
  activePromptResult,
  loading,
  error,
  onSearch,
  onClear,
}) => {
  const [inputValue, setInputValue] = useState("");
  const [useTemplate, setUseTemplate] = useState(true);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = inputValue.trim();
    if (!trimmed || loading) return;
    onSearch(trimmed, useTemplate);
  };

  const handleChipClick = (example: string) => {
    setInputValue(example);
    if (!loading) {
      onSearch(example, useTemplate);
    }
  };

  return (
    <div className="sidebar-section prompt-section">
      <div className="section-title">Vrij zoeken met SigLIP 2 (eigen prompt)</div>
      <form className="prompt-form" onSubmit={handleSubmit}>
        <input
          type="text"
          className="prompt-input"
          placeholder="Bijv. een brug over een gracht, terrasjes..."
          value={inputValue}
          onChange={(e) => setInputValue(e.target.value)}
          maxLength={200}
          disabled={loading}
          aria-label="Zoekprompt voor Amsterdamse straatbeelden"
        />
        <button
          type="submit"
          className="prompt-submit-btn"
          disabled={loading || !inputValue.trim()}
        >
          {loading ? "..." : "Zoek"}
        </button>
      </form>

      <label className="prompt-template-toggle">
        <input
          type="checkbox"
          checked={useTemplate}
          onChange={(e) => setUseTemplate(e.target.checked)}
          disabled={loading}
        />
        <span>
          Sjabloon <code>een straatfoto van ...</code>
        </span>
      </label>

      <div className="prompt-chips">
        {EXAMPLE_PROMPTS.map((ex) => (
          <button
            key={ex}
            type="button"
            className={
              "prompt-chip" +
              (activePromptResult?.prompt.toLowerCase() === ex.toLowerCase()
                ? " active"
                : "")
            }
            onClick={() => handleChipClick(ex)}
            disabled={loading}
          >
            {ex}
          </button>
        ))}
      </div>

      {error && <div className="prompt-error">{error}</div>}

      {activePromptResult && (
        <div className="prompt-active-banner">
          <div className="prompt-active-top">
            <span className="prompt-active-label" title={activePromptResult.effective_text}>
              Actief: <strong>&ldquo;{activePromptResult.prompt}&rdquo;</strong>
            </span>
            <button
              type="button"
              className="prompt-clear-btn"
              onClick={() => {
                setInputValue("");
                onClear();
              }}
            >
              Wis
            </button>
          </div>
          <div className="prompt-active-meta">
            {activePromptResult.query_time_ms.toFixed(0)} ms
            {activePromptResult.cached ? " (cache)" : " (SigLIP 2)"} &middot; max{" "}
            <strong>{activePromptResult.point_max.toFixed(2)}</strong>
          </div>
        </div>
      )}
    </div>
  );
};
