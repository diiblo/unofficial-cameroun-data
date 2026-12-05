import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import type { WebSnapshot } from "../types";

interface MethodologyModalProps {
  open: boolean;
  snapshot: WebSnapshot;
  onClose: () => void;
}

export function MethodologyModal({ open, snapshot, onClose }: MethodologyModalProps) {
  const modalRef = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!open) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", closeOnEscape);
    document.body.classList.add("drawer-open");
    modalRef.current?.focus();
    return () => {
      document.removeEventListener("keydown", closeOnEscape);
      document.body.classList.remove("drawer-open");
      previousFocus?.focus();
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <section
        ref={modalRef}
        tabIndex={-1}
        className="methodology-modal"
        onClick={(event) => event.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-labelledby="methodology-title"
      >
        <div className="modal-header">
          <div>
            <span className="eyebrow">Avertissement & Transparence</span>
            <h2 id="methodology-title">Sources non officielles, limites et méthodologie</h2>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Fermer l’avertissement">
            <X size={18} />
          </button>
        </div>

        <div className="prose-panel">
          <div className="disclaimer-box" role="note">
            <strong>Projet indépendant — Sources non officielles</strong>
            <p>
              Ce site est une initiative indépendante sans aucune affiliation avec une administration, un ministère ou une institution officielle.
              Les informations proviennent exclusivement de <strong>sources publiques non officielles</strong> (publications Telegram structurées automatiquement, avec revue humaine partielle) et peuvent comporter des erreurs, doublons ou omissions.
              Elles ne constituent ni des statistiques officielles ni une preuve judiciaire. L’auteur décline toute responsabilité quant à leur contenu ou leur utilisation.
              En cas de signalement justifié ou de souci, toute donnée peut être corrigée ou retirée et <strong>le site peut être suspendu ou fermé à tout moment</strong>.
            </p>
            <a href="https://github.com/diiblo/unofficial-cameroun-data/issues" target="_blank" rel="noreferrer">
              Signaler une erreur ou demander un retrait ↗
            </a>
          </div>
          <p>
            Ce portail agrège des <strong>événements de sécurité publique signalés sur des publications Telegram publiques</strong>,
            structurés localement puis consolidés par déduplication et revue humaine. Il ne constitue pas un recensement officiel exhaustif.
          </p>
          <h3>1. Intégrité statistique</h3>
          <ul>
            <li>Les comptages portent sur les événements canoniques actifs, jamais sur le nombre brut de publications.</li>
            <li>Seule la révision courante acceptée d’un événement est comptabilisée.</li>
            <li>Un bilan absent reste <code>NULL</code> et s’affiche « Non précisé », jamais zéro.</li>
            <li>Seuls les faits localisés à la ville ou au quartier reçoivent un point; aucun centroïde régional n’est fabriqué.</li>
          </ul>
          <h3>2. Vie privée et vérifiabilité</h3>
          <p>
            Les champs <code>raw_text</code> et <code>clean_text</code> sont exclus des exports publics. Les fiches conservent les liens
            vers les publications Telegram publiques lorsque le canal est configuré.
          </p>
          <h3>3. Limites de couverture</h3>
          <p>
            Les volumes reflètent aussi la densité de remontée citoyenne. L’absence de fait signalé dans une zone ne démontre pas
            l’absence d’incident.
          </p>
          <div className="provenance-grid">
            <div><span>Mode</span><strong>{snapshot.is_demo ? "Démonstration synthétique" : "Export réel PostgreSQL"}</strong></div>
            <div><span>Contrat</span><strong>{snapshot.contract_version} ({snapshot.schema_version})</strong></div>
            <div><span>Export</span><strong>{snapshot.exported_at}</strong></div>
            <div><span>Liens Telegram</span><strong>{snapshot.public_channel_configured ? "Configurés" : "Non configurés"}</strong></div>
          </div>
        </div>
      </section>
    </div>
  );
}
