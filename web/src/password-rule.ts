import { t } from "@lingui/core/macro";

/** The server's minimum for a new password (`AUTH_PASSWORD_VALIDATORS`, 12 characters). */
export const PASSWORD_MIN = 12;

/**
 * The check of a field for a new password: too short says so in a sentence under the field,
 * so the button never seems dead (browser test of 0.9.8, K1). The other rules (a common word,
 * too much like the name) are the server's; its sentence shows above the button.
 */
export function newPasswordRule(value: string): string | null {
  return value.length > 0 && value.length < PASSWORD_MIN
    ? t`Dit wachtwoord is te kort. Gebruik minstens ${PASSWORD_MIN} tekens.`
    : null;
}
