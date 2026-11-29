export function timeAgo(d: Date | null): string {
  if (!d) return "";
  const mins = Math.round((Date.now() - new Date(d).getTime()) / 60000);
  if (mins < 60) return `${Math.max(mins, 1)}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

export function scoreColor(score: number): string {
  if (score >= 80) return "bg-emerald-600 text-white";
  if (score >= 60) return "bg-amber-500 text-white";
  if (score >= 40) return "bg-orange-400 text-white";
  return "bg-zinc-400 text-white";
}

export function sourceLabel(source: string): string {
  const [api, publisher] = source.split(":");
  return publisher ? `${publisher} (via ${api})` : api;
}

export function learnLinks(skill: string) {
  const q = encodeURIComponent(skill);
  return [
    { label: "YouTube", href: `https://www.youtube.com/results?search_query=${q}+full+course` },
    { label: "freeCodeCamp", href: `https://www.freecodecamp.org/news/search/?query=${q}` },
    { label: "Coursera (audit free)", href: `https://www.coursera.org/search?query=${q}&isFree=true` },
  ];
}
