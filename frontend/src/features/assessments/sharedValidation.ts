/**
 * Single source of truth for practical scoring, observation, and identity-note validation.
 * Imported directly by BOTH the online AssessorChecklistPage / AssessorStartAssessmentPage
 * and the offline scoring workspace so online and offline validation rules cannot drift.
 */

export type SharedScoringType = "NUMERIC" | "CATEGORICAL" | "PASS_FAIL";

export const OBSERVATION_MAX_LENGTH = 1000;
export const IDENTITY_NOTE_MAX_LENGTH = 250;
export const SCORE_DECIMAL_PLACES = 2;
export const LONG_DIGIT_REGEX = /(?:\d[\s-]*){6,}/;

export interface ValidatableRubricLevel {
  score_value: string | number | null;
  outcome_value?: string | null;
}

export interface ValidatableCriterion {
  id: number;
  criterion_code: string;
  scoring_type: SharedScoringType;
  max_score: string | number | null;
  mandatory: boolean;
  safety_critical: boolean;
  allowed_outcomes: string[] | null;
  rubric: {
    levels: ValidatableRubricLevel[];
  } | null;
}

export interface CriterionScoreDraftInput {
  score?: string | number | null;
  outcome?: string | null;
  observation?: string | null;
  isNotAssessed?: boolean;
}

export type ValidationOutcome =
  | {
      valid: true;
      score: number | null;
      outcome: string | null;
      observation: string | null;
    }
  | {
      valid: false;
      incomplete: boolean;
      error: string;
    };

export function validateIdentityNote(
  value: string | null | undefined,
): { valid: true; cleaned: string | null } | { valid: false; error: string } {
  const cleaned = value?.trim() || null;
  if (!cleaned) return { valid: true, cleaned: null };
  if (cleaned.length > IDENTITY_NOTE_MAX_LENGTH) {
    return {
      valid: false,
      error: `Identity note must not exceed ${IDENTITY_NOTE_MAX_LENGTH} characters.`,
    };
  }
  if (LONG_DIGIT_REGEX.test(cleaned)) {
    return {
      valid: false,
      error: "Do not record ID numbers or long numeric identifiers in the identity check note.",
    };
  }
  return { valid: true, cleaned };
}

export function validateObservationText(
  value: string | null | undefined,
  options?: { required?: boolean },
): { valid: true; cleaned: string | null } | { valid: false; error: string } {
  const raw = value ?? "";
  if (raw.length > OBSERVATION_MAX_LENGTH) {
    return {
      valid: false,
      error: `Observation text must not exceed ${OBSERVATION_MAX_LENGTH} characters.`,
    };
  }
  const cleaned = raw.trim() || null;
  if (cleaned && cleaned.length > OBSERVATION_MAX_LENGTH) {
    return {
      valid: false,
      error: `Observation text must not exceed ${OBSERVATION_MAX_LENGTH} characters.`,
    };
  }
  if (options?.required && !cleaned) {
    return { valid: false, error: "Observation text must not be blank." };
  }
  return { valid: true, cleaned };
}

function normalizeOptionalScoreString(score: string | number | null | undefined): string | null {
  if (score === null || score === undefined) return null;
  const s = String(score).trim();
  return s.length > 0 ? s : null;
}

/**
 * Exact parity with backend `scoring_service.py::_validate_value_for_criterion`.
 */
export function validateCriterionScore(
  criterion: ValidatableCriterion,
  draft: CriterionScoreDraftInput,
): ValidationOutcome {
  const obsCheck = validateObservationText(draft.observation, { required: false });
  if (!obsCheck.valid) {
    return { valid: false, incomplete: false, error: obsCheck.error };
  }
  const cleanObs = obsCheck.cleaned;
  const cleanOutcome = draft.outcome?.trim() || null;
  const rawScoreStr = normalizeOptionalScoreString(draft.score);
  const notAssessed = Boolean(draft.isNotAssessed) || cleanOutcome === "NOT_ASSESSED";

  if (notAssessed) {
    if (criterion.mandatory || criterion.safety_critical) {
      return {
        valid: false,
        incomplete: false,
        error: `Criterion '${criterion.criterion_code}' is mandatory or safety-critical and cannot be marked NOT_ASSESSED.`,
      };
    }
    if (rawScoreStr !== null) {
      return {
        valid: false,
        incomplete: false,
        error: "Numeric score must be omitted when marking a criterion NOT_ASSESSED.",
      };
    }
    if (!cleanObs || cleanObs.length < 3) {
      return {
        valid: false,
        incomplete: true,
        error: "Provide a reason (at least 3 characters) in observation for NOT_ASSESSED.",
      };
    }
    return { valid: true, score: null, outcome: "NOT_ASSESSED", observation: cleanObs };
  }

  if (criterion.scoring_type === "NUMERIC") {
    if (cleanOutcome !== null) {
      return {
        valid: false,
        incomplete: false,
        error: `Criterion '${criterion.criterion_code}' is NUMERIC and does not accept outcome '${cleanOutcome}'.`,
      };
    }
    if (rawScoreStr === null) {
      return {
        valid: false,
        incomplete: true,
        error: `Criterion '${criterion.criterion_code}' requires a numeric score.`,
      };
    }
    if (!/^-?\d+(?:\.\d+)?$/.test(rawScoreStr)) {
      return { valid: false, incomplete: false, error: "score must be a finite number." };
    }
    const dotIdx = rawScoreStr.indexOf(".");
    if (dotIdx !== -1 && rawScoreStr.length - dotIdx - 1 > SCORE_DECIMAL_PLACES) {
      return {
        valid: false,
        incomplete: false,
        error: `score supports at most ${SCORE_DECIMAL_PLACES} decimal places.`,
      };
    }
    const scoreNum = Number(rawScoreStr);
    if (!Number.isFinite(scoreNum)) {
      return { valid: false, incomplete: false, error: "score must be a finite number." };
    }
    const maxS = criterion.max_score !== null ? Number(criterion.max_score) : 0;
    if (scoreNum < 0 || scoreNum > maxS) {
      return {
        valid: false,
        incomplete: false,
        error: `Score ${scoreNum} out of allowed range [0, ${maxS}] for '${criterion.criterion_code}'.`,
      };
    }
    const discreteLevels = (criterion.rubric?.levels ?? [])
      .map((l) => (l.score_value !== null ? Number(l.score_value) : null))
      .filter((v): v is number => v !== null && Number.isFinite(v));
    if (
      discreteLevels.length > 0 &&
      !discreteLevels.some((lvl) => Math.abs(lvl - scoreNum) < 1e-6)
    ) {
      const sorted = [...new Set(discreteLevels)].sort((a, b) => a - b).join(", ");
      return {
        valid: false,
        incomplete: false,
        error: `Score ${scoreNum} must match one of the rubric levels (${sorted}).`,
      };
    }
    const quantized = Math.round(scoreNum * 100) / 100;
    return { valid: true, score: quantized, outcome: null, observation: cleanObs };
  }

  if (criterion.scoring_type === "CATEGORICAL") {
    if (rawScoreStr !== null) {
      return {
        valid: false,
        incomplete: false,
        error: `Criterion '${criterion.criterion_code}' is CATEGORICAL and does not accept numeric scores.`,
      };
    }
    const allowed = criterion.allowed_outcomes ?? [];
    if (!cleanOutcome) {
      return {
        valid: false,
        incomplete: true,
        error: `Outcome must be one of [${allowed.join(", ")}] for '${criterion.criterion_code}'.`,
      };
    }
    if (!allowed.includes(cleanOutcome)) {
      return {
        valid: false,
        incomplete: false,
        error: `Outcome must be one of [${allowed.join(", ")}] for '${criterion.criterion_code}'.`,
      };
    }
    return { valid: true, score: null, outcome: cleanOutcome, observation: cleanObs };
  }

  if (criterion.scoring_type === "PASS_FAIL") {
    if (rawScoreStr !== null) {
      return {
        valid: false,
        incomplete: false,
        error: `Criterion '${criterion.criterion_code}' is PASS_FAIL and does not accept numeric scores.`,
      };
    }
    if (!cleanOutcome) {
      return {
        valid: false,
        incomplete: true,
        error: `Outcome must be PASS or FAIL for '${criterion.criterion_code}'.`,
      };
    }
    if (cleanOutcome !== "PASS" && cleanOutcome !== "FAIL") {
      return {
        valid: false,
        incomplete: false,
        error: `Outcome must be PASS or FAIL for '${criterion.criterion_code}'.`,
      };
    }
    return { valid: true, score: null, outcome: cleanOutcome, observation: cleanObs };
  }

  return { valid: false, incomplete: false, error: "Unsupported scoring_type." };
}
