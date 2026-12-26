import React, { useEffect, useMemo, useRef, useState } from "react";
import { fetchBootstrap, searchByPrompt } from "./api/client";
import { MapView, type MapViewHandle } from "./components/MapView";
import { ReadmeTab } from "./components/ReadmeTab";
import { Sidebar } from "./components/Sidebar";
import { TopMatchesTab } from "./components/TopMatchesTab";
import type {
  ActiveMetric,
  ActiveTab,
  BasemapId,
  BootstrapPayload,
  PointsMode,
  PromptSearchResult,
  WijkFeature,
} from "./types";

export const App: React.FC = () => {
  const [data, setData] = useState<BootstrapPayload | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<ActiveTab>("map");
  const [activeBasemap, setActiveBasemap] = useState<BasemapId>("pdok_grijs");
  const [activeKenmerkIdx, setActiveKenmerkIdx] = useState<number>(3); // 'bomen en groen'
  const [activeStadsdeel, setActiveStadsdeel] = useState<string>("ALL");
  const [pointsMode, setPointsMode] = useState<PointsMode>("top");
  const [topPointsLimit, setTopPointsLimit] = useState<number>(250);
  const [wijkOpacity, setWijkOpacity] = useState<number>(0.7);

  const [promptResult, setPromptResult] = useState<PromptSearchResult | null>(null);
  const [promptLoading, setPromptLoading] = useState<boolean>(false);
  const [promptError, setPromptError] = useState<string | null>(null);

  const mapRef = useRef<MapViewHandle | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchBootstrap()
      .then((payload) => {
        if (!cancelled) setData(payload);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setBootError(err instanceof Error ? err.message : "Onbekende laadfout.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const activeMetric: ActiveMetric | null = useMemo(() => {
    if (!data) return null;
    if (promptResult) {
      return {
        kind: "prompt",
        label: `“${promptResult.prompt}”`,
        subtitle: promptResult.effective_text,
        vmin: promptResult.vmin,
        vmax: promptResult.vmax,
        colors: data.promptColors,
        kenmerkIdx: null,
        wijkScores: promptResult.wijk_scores,
        getPointScoreInt: (pointIdx) => promptResult.point_scores[pointIdx] ?? 0,
      };
    }
    const k = data.kenmerken[activeKenmerkIdx] ?? data.kenmerken[0];
    return {
      kind: "kenmerk",
      label: k.label,
      vmin: k.vmin,
      vmax: k.vmax,
      colors: k.colors,
      kenmerkIdx: k.id,
      wijkScores: data.wijkenGeoJson.features.map((f) => f.properties.s[k.id]),
      getPointScoreInt: (_pointIdx, pt) => Number(pt[6 + k.id] ?? 0),
    };
  }, [data, promptResult, activeKenmerkIdx]);

  const top5Wijken = useMemo(() => {
    if (!data || !activeMetric) return [];
    const list: Array<{ feature: WijkFeature; score: number }> = [];
    for (const feat of data.wijkenGeoJson.features) {
      if (activeStadsdeel !== "ALL" && feat.properties.sd !== activeStadsdeel) continue;
      const val = activeMetric.wijkScores[feat.properties.i];
      if (val !== null && val !== undefined) {
        list.push({ feature: feat, score: val });
      }
    }
    list.sort((a, b) => b.score - a.score);
    return list.slice(0, 5);
  }, [data, activeMetric, activeStadsdeel]);

  const pointsSummaryText = useMemo(() => {
    if (!data || !activeMetric) return "";
    if (pointsMode === "none") return "Punten verborgen (alleen wijkvlakken).";

    const filteredScores: number[] = [];
    for (let i = 0; i < data.points.length; i++) {
      const pt = data.points[i];
      const sd = pt[2] >= 0 ? data.wijkStadsdelen[pt[2]] : "";
      if (activeStadsdeel === "ALL" || sd === activeStadsdeel) {
        filteredScores.push(activeMetric.getPointScoreInt(i, pt));
      }
    }
    if (pointsMode === "all") {
      return `Alle ${filteredScores.length.toLocaleString("nl-NL")} gesampelde punten zichtbaar.`;
    }
    if (filteredScores.length === 0) return "Geen punten gevonden voor dit filter.";

    filteredScores.sort((a, b) => b - a);
    const chosenCount = Math.min(topPointsLimit, filteredScores.length);
    const maxScore = (filteredScores[0] / 1000.0).toFixed(2);
    const minScore = (filteredScores[chosenCount - 1] / 1000.0).toFixed(2);
    return `Top ${chosenCount} matches getoond (score ${minScore}–${maxScore}).`;
  }, [data, activeMetric, activeStadsdeel, pointsMode, topPointsLimit]);

  const handlePromptSearch = async (prompt: string, useTemplate: boolean) => {
    setPromptLoading(true);
    setPromptError(null);
    try {
      const res = await searchByPrompt(prompt, useTemplate);
      setPromptResult(res);
      if (pointsMode === "none") {
        setPointsMode("top");
      }
    } catch (err: unknown) {
      setPromptError(err instanceof Error ? err.message : "Zoeken mislukt.");
    } finally {
      setPromptLoading(false);
    }
  };

  const handleSelectKenmerk = (idx: number) => {
    setPromptResult(null);
    setPromptError(null);
    setActiveKenmerkIdx(idx);
  };

  const handleClickWijk = (wijkCode: string) => {
    setActiveTab("map");
    window.setTimeout(() => mapRef.current?.flyToWijk(wijkCode), 70);
  };

  const handleSelectPointFromGallery = (pointIdx: number) => {
    setActiveTab("map");
    if (pointsMode === "none") setPointsMode("top");
    window.setTimeout(() => mapRef.current?.flyToPoint(pointIdx), 80);
  };

  if (bootError) {
    return (
      <div className="boot-screen">
        <div className="boot-card error">
          <h2>Kan geen verbinding maken met de backend</h2>
          <p>{bootError}</p>
          <p className="boot-hint">
            Controleer of de Python FastAPI-server draait op poort 8000 en ververs de pagina.
          </p>
        </div>
      </div>
    );
  }

  if (!data || !activeMetric) {
    return (
      <div className="boot-screen">
        <div className="boot-card">
          <div className="spinner" />
          <h2>Amsterdamse Wijken laden...</h2>
          <p>110 wijkpolygonen en 7.477 SigLIP 2-locaties worden opgehaald.</p>
        </div>
      </div>
    );
  }

  return (
    <div className="app-shell">
      <Sidebar
        data={data}
        activeMetric={activeMetric}
        activeBasemap={activeBasemap}
        activeStadsdeel={activeStadsdeel}
        pointsMode={pointsMode}
        topPointsLimit={topPointsLimit}
        wijkOpacity={wijkOpacity}
        pointsSummaryText={pointsSummaryText}
        top5Wijken={top5Wijken}
        promptResult={promptResult}
        promptLoading={promptLoading}
        promptError={promptError}
        onSelectBasemap={setActiveBasemap}
        onSelectKenmerk={handleSelectKenmerk}
        onPromptSearch={handlePromptSearch}
        onClearPrompt={() => {
          setPromptResult(null);
          setPromptError(null);
        }}
        onPointsModeChange={setPointsMode}
        onTopPointsLimitChange={setTopPointsLimit}
        onOpacityChange={setWijkOpacity}
        onStadsdeelChange={setActiveStadsdeel}
        onClickWijk={handleClickWijk}
      />

      <main className="main-panel">
        <header className="tab-bar">
          <div className="tabs">
            <button
              type="button"
              className={"tab-btn" + (activeTab === "map" ? " active" : "")}
              onClick={() => setActiveTab("map")}
            >
              Kaart &amp; Wijken
            </button>
            <button
              type="button"
              className={"tab-btn" + (activeTab === "gallery" ? " active" : "")}
              onClick={() => setActiveTab("gallery")}
            >
              Top resultaten
            </button>
            <button
              type="button"
              className={"tab-btn" + (activeTab === "readme" ? " active" : "")}
              onClick={() => setActiveTab("readme")}
            >
              README &amp; Werkwijze
            </button>
          </div>
          <div className="tab-status">
            {activeMetric.kind === "prompt"
              ? `Live prompt: ${activeMetric.label} · Hover op een punt voor de thumbnail`
              : "Hover op een punt voor de straat-thumbnail · Klik op een wijk voor alle scores"}
          </div>
        </header>

        <section className={"tab-pane" + (activeTab === "map" ? " active" : "")}>
          <MapView
            ref={mapRef}
            data={data}
            activeMetric={activeMetric}
            activeBasemap={activeBasemap}
            activeStadsdeel={activeStadsdeel}
            pointsMode={pointsMode}
            topPointsLimit={topPointsLimit}
            wijkOpacity={wijkOpacity}
            visible={activeTab === "map"}
          />
        </section>

        <section className={"tab-pane" + (activeTab === "gallery" ? " active" : "")}>
          {activeTab === "gallery" && (
            <TopMatchesTab
              data={data}
              activeMetric={activeMetric}
              activeStadsdeel={activeStadsdeel}
              onSelectPoint={handleSelectPointFromGallery}
            />
          )}
        </section>

        <section className={"tab-pane" + (activeTab === "readme" ? " active" : "")}>
          <ReadmeTab data={data} />
        </section>
      </main>
    </div>
  );
};
