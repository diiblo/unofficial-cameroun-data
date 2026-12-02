import type { WebSnapshot } from "../types";

interface MethodologyPageProps {
  snapshot: WebSnapshot;
}

export function MethodologyPage({ snapshot }: MethodologyPageProps) {
  return (
    <div className="page-stack">
      <div className="panel prose-panel">
        <h2>Méthodologie, sources et limites</h2>
        <p>
          Cet observatoire présente des <strong>événements de sécurité publique signalés sur une chaîne Telegram publique</strong>,
          structurés localement puis consolidés par déduplication et revue humaine. Il ne constitue pas un recensement
          officiel exhaustif.
        </p>

        <h3>1. Règles d’intégrité statistique</h3>
        <ul>
          <li>
            <strong>Déduplication canonique</strong> : les comptages portent exclusivement sur les événements canoniques
            actifs, jamais sur le nombre brut de publications Telegram.
          </li>
          <li>
            <strong>Non-cumul des bilans</strong> : lorsqu’un même événement fait l’objet d’une mise à jour (ex. « 2 morts »
            puis « 3 morts »), seule la révision courante acceptée est comptabilisée.
          </li>
          <li>
            <strong>Préservation des inconnus</strong> : un bilan absent reste <code>NULL</code> (« Non précisé ») et n’est
            jamais transformé en zéro.
          </li>
          <li>
            <strong>Honnêteté géographique</strong> : seuls les faits localisés au niveau <em>Ville</em> ou <em>Quartier</em>{" "}
            reçoivent un point sur la carte ; les faits connus uniquement au niveau régional sont comptabilisés dans la
            choroplèthe sans centroïde artificiel.
          </li>
        </ul>

        <h3>2. Protection des données personnelles et sources d’origine</h3>
        <p>
          Les textes bruts (<code>raw_text</code>, <code>clean_text</code>) et identités d’opérateurs sont exclus des exports
          publics afin d’éviter toute diffusion de noms de victimes, numéros de téléphone ou accusations non jugées. Pour la
          vérifiabilité, chaque fiche peut renvoyer directement vers le message Telegram public d’origine lorsque{" "}
          <code>TELEGRAM_PUBLIC_CHANNEL_USERNAME</code> est configuré.
        </p>

        <h3>3. Biais de couverture connus</h3>
        <p>
          Les volumes bruts reflètent aussi la densité de remontée citoyenne (plus élevée dans les grands pôles urbains
          comme Douala et Yaoundé que dans certaines zones rurales). L’absence d’événement signalé dans une zone ne prouve
          pas l’absence d’incident.
        </p>

        <h3>4. Provenance du snapshot chargé</h3>
        <div className="provenance-grid">
          <div>
            <span>Mode</span>
            <strong>{snapshot.is_demo ? "Démonstration synthétique" : "Export réel PostgreSQL"}</strong>
          </div>
          <div>
            <span>Contrat analytique</span>
            <strong>{snapshot.contract_version} ({snapshot.schema_version})</strong>
          </div>
          <div>
            <span>Date d’export</span>
            <strong>{snapshot.exported_at}</strong>
          </div>
          <div>
            <span>Liens Telegram configurés</span>
            <strong>{snapshot.public_channel_configured ? "Oui" : "Non"}</strong>
          </div>
        </div>
      </div>
    </div>
  );
}
