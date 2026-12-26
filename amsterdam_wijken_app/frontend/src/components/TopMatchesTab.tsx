import React, { useMemo } from "react";
import type { ActiveMetric, BootstrapPayload } from "../types";
import { buildThumbnailUrl } from "../utils/colors";

interface TopMatchesTabProps {
  data: BootstrapPayload;
  activeMetric: ActiveMetric;
  activeStadsdeel: string;
  onSelectPoint: (pointIdx: number) => void;
}

export const TopMatchesTab: React.FC<TopMatchesTabProps> = ({
  data,
  activeMetric,
  activeStadsdeel,
  onSelectPoint,
}) => {
  const topItems = useMemo(() => {
    const scored: Array<{ idx: number; score: number }> = [];
    for (let i = 0; i < data.points.length; i++) {
      const pt = data.points[i];
      const sd = pt[2] >= 0 ? data.wijkStadsdelen[pt[2]] : "";
      if (activeStadsdeel !== "ALL" && sd !== activeStadsdeel) continue;
      scored.push({
        idx: i,
        score: activeMetric.getPointScoreInt(i, pt) / 1000.0,
      });
    }
    scored.sort((a, b) => b.score - a.score);
    return scored.slice(0, 24);
  }, [data, activeMetric, activeStadsdeel]);

  return (
    <div className="gallery-pane">
      <div className="gallery-header">
        <div>
          <h2>
            Top 24 matches:{" "}
            <span className={activeMetric.kind === "prompt" ? "prompt-score" : ""}>
              {activeMetric.label}
            </span>
          </h2>
          <p>
            {activeStadsdeel === "ALL"
              ? "Heel Amsterdam"
              : `Stadsdeel ${activeStadsdeel}`}{" "}
            &middot; Klik op een straatbeeld om direct naar die locatie op de kaart te gaan.
          </p>
        </div>
      </div>

      <div className="gallery-grid">
        {topItems.map(({ idx, score }, rank) => {
          const pt = data.points[idx];
          const wijkNaam = pt[2] >= 0 ? data.wijkNames[pt[2]] : "Onbekend";
          const sdNaam = pt[2] >= 0 ? data.wijkStadsdelen[pt[2]] : "";
          const year = pt[3] || "-";
          const thumbUrl = buildThumbnailUrl(data.apiBase, pt[4], pt[5], 400);

          return (
            <button
              key={pt[4]}
              type="button"
              className="gallery-card"
              onClick={() => onSelectPoint(idx)}
            >
              <div className="gallery-img-wrap">
                <img src={thumbUrl} alt={`${wijkNaam} (${year})`} loading="lazy" />
                <span className="gallery-rank">#{rank + 1}</span>
                <span
                  className={
                    "gallery-score" +
                    (activeMetric.kind === "prompt" ? " prompt-bg" : "")
                  }
                >
                  {score.toFixed(3)}
                </span>
              </div>
              <div className="gallery-card-body">
                <div className="gallery-wijk">{wijkNaam}</div>
                <div className="gallery-meta">
                  {sdNaam} &middot; {year}
                </div>
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
};
