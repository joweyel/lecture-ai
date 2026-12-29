/**
 * A database enum value as a reader should see it: underscores become spaces
 * and the first letter is capitalised, so `exercise_sheet` reads
 * "Exercise sheet". Only the first word is capitalised, because the rest are
 * ordinary nouns rather than a title.
 */
export function enumLabel(value: string): string {
  const words = value.replace(/_/g, " ")
  return words.charAt(0).toUpperCase() + words.slice(1)
}
