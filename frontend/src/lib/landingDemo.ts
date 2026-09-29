/**
 * The little lesson on the landing page, as data.
 *
 * It is a binary search, played the way Mentor's videos play one: the
 * cell being talked about is highlighted, the ones ruled out fade, and
 * low / mid / high move to where the narration says they are. Kept here
 * rather than inside the component so a test can check that the search
 * it shows is actually a correct binary search — a demo of a tutor that
 * teaches the algorithm wrong would be worse than no demo.
 */

export const DEMO_VALUES = [2, 5, 8, 12, 16, 23, 38, 56, 72, 91] as const;
export const DEMO_TARGET = 23;

export type CellState = "default" | "muted" | "highlighted" | "active";

export interface DemoStep {
  caption: string;
  low?: number;
  high?: number;
  mid?: number;
  /** Indexes already ruled out. */
  ruledOut: readonly number[];
  found?: boolean;
}

const range = (from: number, to: number) =>
  Array.from({ length: to - from + 1 }, (_, k) => from + k);

export const DEMO_STEPS: readonly DemoStep[] = [
  { caption: "Find 23 in a sorted list of ten numbers.", ruledOut: [] },
  {
    caption: "Start with the whole list. low and high mark its ends.",
    low: 0, high: 9, ruledOut: [],
  },
  {
    caption: "Look at the middle: 16.",
    low: 0, high: 9, mid: 4, ruledOut: [],
  },
  {
    caption: "16 is less than 23, so 16 and everything before it can go.",
    low: 5, high: 9, ruledOut: range(0, 4),
  },
  {
    caption: "The middle of what's left: 56.",
    low: 5, high: 9, mid: 7, ruledOut: range(0, 4),
  },
  {
    caption: "56 is more than 23, so drop 56 and everything after it.",
    low: 5, high: 6, ruledOut: [...range(0, 4), ...range(7, 9)],
  },
  {
    caption: "The middle again: 23. Found in three looks, not ten.",
    low: 5, high: 6, mid: 5, ruledOut: [...range(0, 4), ...range(7, 9)],
    found: true,
  },
];

/** How one cell is drawn at one step: the same four states the videos use. */
export function cellState(step: DemoStep, index: number): CellState {
  if (step.mid === index) return step.found ? "active" : "highlighted";
  if (step.ruledOut.includes(index)) return "muted";
  return "default";
}

/** Milliseconds each step stays on screen. */
export const DEMO_STEP_MS = 2600;
