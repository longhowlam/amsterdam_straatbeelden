import React from "react";
import type { BootstrapPayload } from "../types";

interface ReadmeTabProps {
  data: BootstrapPayload;
}

export const ReadmeTab: React.FC<ReadmeTabProps> = ({ data }) => {
  const { stats } = data;
  const totalImgFmt = stats.totalImages.toLocaleString("nl-NL");

  return (
    <div className="readme-pane">
      <article className="readme-container">
        <h2>Hoe deze kaart &amp; zoekmachine tot stand zijn gekomen</h2>
        <p>
          Deze webapplicatie brengt het straatbeeld van alle{" "}
          <b>{stats.totalWijken} Amsterdamse wijken</b> (verdeeld over{" "}
          {stats.totalStadsdelen} stadsdelen) in beeld. Hiervoor zijn{" "}
          <b>{totalImgFmt} gestratificeerd gesampelde straatfoto&apos;s</b> van Gemeente
          Amsterdam geanalyseerd én geëmbed met <b>Google SigLIP 2</b>, waardoor je nu zowel
          voorberekende wijkprofielen kunt verkennen als <b>live in vrije tekst</b> kunt zoeken
          door heel Amsterdam.
        </p>

        <div className="stat-row">
          <span className="stat-pill">
            <b>{totalImgFmt}</b> gescoorde straatbeelden
          </span>
          <span className="stat-pill">
            <b>{stats.totalWijken}</b> wijken
          </span>
          <span className="stat-pill">
            <b>768-dim</b> SigLIP 2 embeddings
          </span>
          {Object.entries(stats.yearCounts).map(([yr, cnt]) => (
            <span className="stat-pill" key={yr}>
              <b>{yr}</b>: {cnt.toLocaleString("nl-NL")}
            </span>
          ))}
        </div>

        <div className="pipeline-grid">
          <div className="pipeline-step">
            <span className="step-num">Stap 1</span>
            <h4>Wijken &amp; Sampling</h4>
            <p>
              110 wijkpolygonen via Amsterdam GeoJSON API; ~68 random{" "}
              <em>point-in-polygon</em> locaties per wijk.
            </p>
          </div>
          <div className="pipeline-step">
            <span className="step-num">Stap 2</span>
            <h4>Thumbnails ophalen</h4>
            <p>
              512&times;341 perspectief-uitsnedes via de openbare Panorama Thumbnail API (~25
              KB/foto).
            </p>
          </div>
          <div className="pipeline-step">
            <span className="step-num">Stap 3</span>
            <h4>SigLIP 2 Embeddings</h4>
            <p>
              Alle {totalImgFmt} foto&apos;s zijn geëmbed met{" "}
              <code>google/siglip2-base-patch16-naflex</code> (768-dim vectoren).
            </p>
          </div>
          <div className="pipeline-step">
            <span className="step-num">Stap 4</span>
            <h4>Live Prompt-zoeken</h4>
            <p>
              Jouw zoekprompt gaat door exact dezelfde SigLIP 2 text-encoder en matcht binnen
              ~150 ms op alle {totalImgFmt} locaties.
            </p>
          </div>
        </div>

        <h3>Stap 1 — Wijkpolygonen &amp; gestratificeerde sampling</h3>
        <p>
          Om te voorkomen dat drukke hoofdwegen en het centrum oververtegenwoordigd raken, zijn
          eerst alle actieve wijken en stadsdelen opgehaald via de openbare{" "}
          <b>Gemeente Amsterdam Gebiedsindeling API</b> (
          <code>api.data.amsterdam.nl/v1/gebieden/wijken/</code>).
        </p>
        <ul>
          <li>
            Binnen elke wijkpolygoon zijn uniform willekeurige GPS-punten getrokken (
            <em>point-in-polygon</em>-check).
          </li>
          <li>
            Per punt is via <code>api.data.amsterdam.nl/panorama/panoramas/</code> gezocht naar
            recente land-opnames (<code>tags=surface-land</code>,{" "}
            <code>timestamp_after=2022-01-01</code>, straal 120 m) met een minimale onderlinge
            afstand van <b>15 meter</b>.
          </li>
          <li>
            <b>Gevelgerichte kijkrichting:</b> in plaats van recht de weg op te kijken (veel
            asfalt), is de virtuele camera waar mogelijk loodrecht op de rijrichting (
            <code>camera_heading &plusmn; 90&deg;</code>) gedraaid richting gevels, stoep,
            bomen, fietsen en grachten.
          </li>
        </ul>

        <h3>Stap 2 — Perspectief-thumbnails zonder bolvervorming</h3>
        <p>
          Via het openbare <b>Amsterdam Panorama Thumbnail-endpoint</b> (
          <code>/panorama/thumbnail/&lt;pano_id&gt;/</code>) zijn vlakke perspectief-uitsnedes
          opgevraagd met <code>width=512</code>, <code>aspect=1.5</code> (
          <code>512&times;341 px</code>), <code>fov=90&deg;</code> en <code>horizon=0.3</code>.
          In deze webapplicatie worden de foto&apos;s niet op de server opgeslagen: bij hover
          of klik haalt je browser de thumbnail direct op bij Gemeente Amsterdam.
        </p>

        <h3>Stap 3 — Vision-embeddings met Google SigLIP 2</h3>
        <p>
          Alle {totalImgFmt} straatbeelden zijn door{" "}
          <code>google/siglip2-base-patch16-naflex</code> gehaald. Dit model ondersteunt native
          Nederlands (Gemma-tokenizer), behoudt de landschapsverhouding (NaFlex) en levert per
          foto een genormaliseerde <b>768-dimensionale vector</b> op (opgeslagen in{" "}
          <code>image_embeddings.npz</code>, slechts 10,2 MB).
        </p>

        <h3>Stap 4 — Hoe het live prompt-zoeken in de backend werkt</h3>
        <ul>
          <li>
            Wanneer je links een eigen prompt intypt (bijv.{" "}
            <em>&ldquo;gezellige terrasjes&rdquo;</em> of <em>&ldquo;tramrails&rdquo;</em>),
            stuurt de React-frontend die tekst naar de Python FastAPI-backend (
            <code>POST /api/search</code>).
          </li>
          <li>
            De backend haalt uitsluitend jouw korte zoektekst door <b>exact hetzelfde</b>{" "}
            SigLIP 2-model (<code>get_text_features</code>, standaard in het sjabloon{" "}
            <code>&quot;een straatfoto van &lt;prompt&gt;&quot;</code> in kleine letters).
          </li>
          <li>
            Met één snelle matrixvermenigvuldiging tegen alle {totalImgFmt} in-memory
            beeldembeddings + de originele <code>logit_scale</code>, <code>logit_bias</code> en{" "}
            <code>sigmoid</code> berekent de server binnen fracties van een seconde voor elk
            straatbeeld én elke wijk een match-score tussen 0 en 1.
          </li>
          <li>
            De kaart kleurt direct alle {stats.totalWijken} wijken én toont de best matchende
            locaties als aanklikbare punten met live straatbeeld-thumbnails.
          </li>
        </ul>

        <div className="callout">
          <b>Interpretatietip:</b> Een SigLIP 2-score is een relatieve visuele herkenningsscore
          (0–1), geen exacte objecttelling. Gebruik bij korte zelfstandige naamwoorden het
          sjabloon <code>een straatfoto van ...</code>; zet het vinkje uit als je een volledige
          zin of Engelse beschrijving wilt testen.
        </div>
      </article>
    </div>
  );
};
