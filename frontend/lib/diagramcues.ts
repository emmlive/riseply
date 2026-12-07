// Follow-along tags. When the coach explains a drawing it writes [[at:2]] before the
// sentence where it starts on the 2nd part, and [[at:2.3]] before the 3rd line inside
// that part. They are not words: they are never shown or spoken, only used to light
// up the right box. (No imports: this file is also run by the tests directly.)

/** Every tag, with the space before it. Use with replace(). */
export const AT_TAGS = /[ \t]*\[\[at:\d{1,2}(?:\.\d{1,2})?\]\]/gi;
/** One tag as a capture group, for split(). */
export const AT_SPLIT = /(\[\[at:\d{1,2}(?:\.\d{1,2})?\]\])/i;

export interface DiagramCue { word: number; part: number; item: number }   // 0-based; item -1 = the whole part

export function stripCues(text: string): string {
  return (text || "").replace(AT_TAGS, "");
}

/** "[[at:2.3]]" -> { part: 1, item: 2 }; null when it is not a tag. */
export function parseCueTag(tag: string): { part: number; item: number } | null {
  const m = /^\[\[at:(\d{1,2})(?:\.(\d{1,2}))?\]\]$/i.exec(tag);
  if (!m) return null;
  const part = Number(m[1]) - 1;
  if (part < 0) return null;
  return { part, item: m[2] ? Number(m[2]) - 1 : -1 };
}
