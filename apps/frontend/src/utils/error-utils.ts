/**
 * Extract a user-facing message from API or other errors.
 *
 * API errors thrown by BaseApiClient have the shape:
 *   message: "API error: 400 - Cannot execute tests due to ..."
 *   data:    { detail: "Cannot execute tests due to ..." }
 *
 * This helper strips the "API error: {status} - " prefix and
 * returns the clean detail string.
 */
export function getApiErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) {
    const msg = error.message;
    if (msg.startsWith('API error: ')) {
      // A check of the whole body reads "body: Value error, ..." from pydantic.
      const detail = msg
        .replace(/^API error: \d+ - /, '')
        .replace(/^body: /, '')
        .replace(/^Value error, /, '');
      return detail || fallback;
    }
    return msg;
  }
  return fallback;
}

/** A refused target, and the condition row (1-based) it names, if any. */
export interface TargetApiError {
  condition: number | null;
  message: string;
}

const INVALID_TARGET = /^(?:Invalid config: )?Invalid target: /;
const CONDITION_ROW = /^Condition (\d+): /;

/**
 * The API's refusal of a target (a 422 "Invalid target: ..."), split into the
 * condition row it names and the words to show there; null for any other error.
 */
export function targetApiError(error: unknown): TargetApiError | null {
  if (!(error instanceof Error)) return null;
  const detail = getApiErrorMessage(error, '');
  if (!INVALID_TARGET.test(detail)) return null;
  const words = detail.replace(INVALID_TARGET, '');
  const row = CONDITION_ROW.exec(words);
  return row
    ? { condition: Number(row[1]), message: words.replace(CONDITION_ROW, '') }
    : { condition: null, message: words };
}
