import type { EventFields } from "./types";

export const TAXONOMY_LABELS: Record<string, string> = {
  ARMED_CONFLICT: "Conflit armé", CRIME: "Criminalité", ACCIDENT: "Accident",
  CIVIL_UNREST: "Troubles civils", DISASTER: "Catastrophe", HEALTH: "Santé",
  HUMAN_RIGHTS: "Droits humains", OTHER: "Autre",
  THEFT: "Vol", ASSAULT: "Agression", KIDNAPPING: "Enlèvement", HOMICIDE: "Homicide",
  ROAD_ACCIDENT: "Accident routier", FIRE: "Incendie", FLOOD: "Inondation",
};

export const CONTEXT_LABELS: Record<string, string> = {
  GENDER_BASED: "Basé sur le genre", CHILD_INVOLVED: "Enfant impliqué", DOMESTIC: "Domestique",
  ROAD_TRAFFIC: "Trafic routier", POLITICAL: "Politique", COMMUNAL: "Communautaire",
  TERRORISM: "Terrorisme", SECURITY_FORCES: "Forces de sécurité", ARMED_GROUP: "Groupe armé",
  ELECTION: "Élection", SCHOOL: "Milieu scolaire", HEALTHCARE: "Santé", DISPLACEMENT: "Déplacement",
  NATURAL_HAZARD: "Aléa naturel", ECONOMIC: "Économique", WAR: "Guerre",
  REBELLION: "Rébellion", SEPARATIST_CONFLICT: "Conflit séparatiste", WORKPLACE: "Lieu de travail",
  MARKET: "Marché", RELIGIOUS: "Religieux", PROTEST_CONTEXT: "Manifestation",
  STRIKE_CONTEXT: "Grève", UNKNOWN_CONTEXT: "Contexte non précisé",
};

export function taxonomyLabel(value: string): string {
  return TAXONOMY_LABELS[value] ?? value.replaceAll("_", " ").toLocaleLowerCase("fr");
}

export function contextLabel(value: string): string {
  return CONTEXT_LABELS[value] ?? taxonomyLabel(value);
}

export function parseNullableImpact(value: string): number | null {
  if (value.trim() === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? Math.max(0, Math.trunc(parsed)) : null;
}

export function formatDate(value: string | null): string {
  if (!value) return "Date non précisée";
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? value : new Intl.DateTimeFormat("fr-FR", { dateStyle: "medium", timeStyle: value.includes("T") ? "short" : undefined }).format(date);
}

export function formatDuration(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds)) return "—";
  const total = Math.max(0, Math.round(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remaining = total % 60;
  return [hours ? `${hours}h` : "", minutes || hours ? `${minutes}m` : "", `${remaining}s`].filter(Boolean).join(" ");
}

export function progressWidth(value: number, total: number): number {
  if (!Number.isFinite(value) || !Number.isFinite(total) || total <= 0) return 0;
  return Math.min(100, Math.max(0, value / total * 100));
}

export function isFieldsDirty(current: EventFields, original: EventFields): boolean {
  return JSON.stringify(current) !== JSON.stringify(original);
}
