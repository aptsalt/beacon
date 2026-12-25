import type { ActionState } from "./types";

/** Answer text after a failed run: keep what arrived, and always say it is incomplete. */
export const withRunError = (text: string, message: string) =>
  `${text}${text ? "\n\n" : ""}⚠️ ${message}`;

/** A decision that never reached the server is still undecided, not a denial. */
export const undecided = (message: string): ActionState =>
  ({ status: "pending", result: `⚠️ ${message}. Try again.` });
