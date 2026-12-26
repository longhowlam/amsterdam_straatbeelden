import React from "react";
import type {
  ActiveMetric,
  BasemapId,
  BootstrapPayload,
  PointsMode,
  PromptSearchResult,
  WijkFeature,
} from "../types";
import { PromptSearchBox } from "./PromptSearchBox";

const BASEMAP_OPTIONS: Array<{ id: BasemapId; label: string }> = [
  { id: "pdok_grijs", label: "PDOK Grijs" },
  { id: "pdok_pastel", label: "PDOK Pastel" },
  { id: "pdok_standaard", label: "PDOK Standaard" },
  { id: "pdok_luchtfoto", label: "PDOK Luchtfoto" },
];

interface SidebarProps {
  data: BootstrapPayload;
  activeMetric: ActiveMetric;
  activeBasemap: BasemapId;
  activeStadsdeel: string;
  pointsMode: PointsMode;
  topPointsLimit: number;
  wijkOpacity: number;
  pointsSummaryText: string;
  top5Wijken: Array<{ feature: WijkFeature; score: number }>;
  promptResult: PromptSearchResult | null;
  promptLoading: boolean;
  promptError: string | null;
  onSelectBasemap: (id: BasemapId) => void;
  onSelectKenmerk: (idx: number) => void;
  onPromptSearch: (prompt: string, useTemplate: boolean) => void;
  onClearPrompt: () => void;
  onPointsModeChange: (mode: PointsMode) => void;
  onTopPointsLimitChange: (limit: number) => void;
  onOpacityChange: (opacity: number) => void;
  onStadsdeelChange: (sd: string) => void;
  onClickWijk: (wijkCode: string) => void;
}

export const Sidebar: React.FC<SidebarProps> = ({
  data,
  activeMetric,
  activeBasemap,
  activeStadsdeel,
  pointsMode,
  topPointsLimit,
  wijkOpacity,
  pointsSummaryText,
  top5Wijken,
  promptResult,
  promptLoading,
  promptError,
  onSelectBasemap,
  onSelectKenmerk,
  onPromptSearch,
  onClearPrompt,
  onPointsModeChange,
  onTopPointsLimitChange,
  onOpacityChange,
  onStadsdeelChange,
  onClickWijk,
}) => {
  const totalImgFmt = data.stats.totalImages.toLocaleString("nl-NL");

  return (
    <aside className="sidebar">
      <div className="sidebar-header">
        <h1>Amsterdamse Wijken in Beeld</h1>
        <p>
          {totalImgFmt} straatbeelden &middot; {data.stats.totalWijken} wijken &middot; Google
          SigLIP 2
        </p>
      </div>

      {/* NIEUW: Live natural-language prompt zoekbox */}
      <PromptSearchBox
        activePromptResult={promptResult}
        loading={promptLoading}
        error={promptError}
        onSearch={onPromptSearch}
        onClear={onClearPrompt}
      />

      {/* 1. Kaarttype */}
      <div className="sidebar-section">
        <div className="section-title">1. Kaarttype</div>
        <div className="basemap-grid">
          {BASEMAP_OPTIONS.map((bm) => (
            <button
              key={bm.id}
              type="button"
              className={"basemap-btn" + (activeBasemap === bm.id ? " active" : "")}
              onClick={() => onSelectBasemap(bm.id)}
            >
              {bm.label}
            </button>
          ))}
        </div>
      </div>

      {/* 2. Voorberekende kenmerken */}
      <div className="sidebar-section">
        <div className="section-title">2. Voorberekende kenmerken (SigLIP 2)</div>
        <div className="kenmerk-list">
          {data.kenmerken.map((k, idx) => {
            const isActive = activeMetric.kind === "kenmerk" && activeMetric.kenmerkIdx === idx;
            return (
              <button
                key={k.name}
                type="button"
                className={"kenmerk-btn" + (isActive ? " active" : "")}
                onClick={() => onSelectKenmerk(idx)}
              >
                <span
                  className="kenmerk-swatch"
                  style={{ background: k.colors[k.colors.length - 1] }}
                />
                <span className="kenmerk-name">{k.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* 3. Punten & Weergave */}
      <div className="sidebar-section">
        <div className="section-title">3. Punten &amp; Weergave</div>
        <div className="mode-group">
          <button
            type="button"
            className={"mode-btn" + (pointsMode === "top" ? " active" : "")}
            onClick={() => onPointsModeChange("top")}
          >
            Top matches
          </button>
          <button
            type="button"
            className={"mode-btn" + (pointsMode === "all" ? " active" : "")}
            onClick={() => onPointsModeChange("all")}
          >
            Alle ({totalImgFmt})
          </button>
          <button
            type="button"
            className={"mode-btn" + (pointsMode === "none" ? " active" : "")}
            onClick={() => onPointsModeChange("none")}
          >
            Uit
          </button>
        </div>

        {pointsMode === "top" && (
          <div className="control-row">
            <span>Aantal top-punten ({topPointsLimit})</span>
            <input
              type="range"
              min={25}
              max={1000}
              step={25}
              value={topPointsLimit}
              onChange={(e) => onTopPointsLimitChange(Number(e.target.value))}
            />
          </div>
        )}

        <div className="points-summary">{pointsSummaryText}</div>

        <div className="control-row">
          <span>Wijk-dekking ({Math.round(wijkOpacity * 100)}%)</span>
          <input
            type="range"
            min={0}
            max={90}
            value={Math.round(wijkOpacity * 100)}
            onChange={(e) => onOpacityChange(Number(e.target.value) / 100)}
          />
        </div>

        <div className="control-row">
          <span>Stadsdeel</span>
          <select
            value={activeStadsdeel}
            onChange={(e) => onStadsdeelChange(e.target.value)}
          >
            <option value="ALL">Alle stadsdelen ({data.stadsdelen.length})</option>
            {data.stadsdelen.map((sd) => (
              <option key={sd} value={sd}>
                {sd}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* 4. Legenda & Top 5 wijken */}
      <div className="sidebar-section">
        <div className="section-title">
          Legenda &amp; Top 5 wijken
          {activeMetric.kind === "prompt" ? " (prompt)" : ""}
        </div>
        <div
          className="legend-bar"
          style={{
            background: `linear-gradient(90deg, ${activeMetric.colors.join(", ")})`,
          }}
        />
        <div className="legend-labels">
          <span>{activeMetric.vmin.toFixed(2)}</span>
          <span>5e–95e percentiel</span>
          <span>{activeMetric.vmax.toFixed(2)}</span>
        </div>
        <ul className="top5-list">
          {top5Wijken.map(({ feature, score }, i) => (
            <li
              key={feature.properties.code}
              className="top5-item"
              title={`Zoom naar ${feature.properties.naam} (${feature.properties.sd})`}
              onClick={() => onClickWijk(feature.properties.code)}
            >
              <span className="top5-rank">#{i + 1}</span>
              <span className="top5-name">{feature.properties.naam}</span>
              <span
                className={
                  "top5-score" + (activeMetric.kind === "prompt" ? " prompt-score" : "")
                }
              >
                {score.toFixed(2)}
              </span>
            </li>
          ))}
        </ul>
      </div>
    </aside>
  );
};
