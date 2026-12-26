import React from "react";
import type { ActiveMetric, WijkProperties } from "../types";

interface WijkHoverBadgeProps {
  hoveredWijk: WijkProperties | null;
  activeMetric: ActiveMetric;
}

export const WijkHoverBadge: React.FC<WijkHoverBadgeProps> = ({
  hoveredWijk,
  activeMetric,
}) => {
  if (!hoveredWijk) {
    return (
      <div className="wijk-hover-badge">
        <div className="badge-title">{activeMetric.label}</div>
        <div className="badge-sub">
          Hover op een wijk voor de wijkscore, of op een punt voor de straat-thumbnail.
        </div>
      </div>
    );
  }

  const val = activeMetric.wijkScores[hoveredWijk.i];
  const scoreTxt = val === null || val === undefined ? "n.v.t." : val.toFixed(3);

  return (
    <div className="wijk-hover-badge">
      <div className="badge-title">{hoveredWijk.naam}</div>
      <div className="badge-sub">
        {hoveredWijk.sd} &middot; {hoveredWijk.n} foto&apos;s &middot; top:{" "}
        <b>{hoveredWijk.top || "-"}</b>
      </div>
      <div className="badge-score">
        <span>{activeMetric.label}</span>
        <strong className={activeMetric.kind === "prompt" ? "prompt-score" : ""}>
          {scoreTxt}
        </strong>
      </div>
    </div>
  );
};
