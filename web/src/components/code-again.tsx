import { t } from "@lingui/core/macro";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { Button, Input, Label, TextField } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { ErrorAlert } from "./page";
import { CodeField } from "./second-factor-setup";

/** Whether the server asks for the code again: the session typed no code of the factor
 * since it was set up (or signed in before the update), see `reauthenticate`. */
export function needsCodeAgain(error: unknown): boolean {
  return error instanceof ApiFailure && error.code === "second_factor_session_required";
}

/**
 * The password and the code from the app again, in place: `reauthenticate` notes that this
 * session typed the code, then `onDone` tries what was refused once more.
 */
export function CodeAgain({ onDone }: { onDone: () => void }) {
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const confirm = useMutation({
    gcTime: 0,
    mutationFn: async () => {
      const { error, response } = await api.POST("/api/v1/auth/reauthenticate", {
        body: { password, code: code.replace(/\s/g, "") },
      });
      if (!response.ok) throw new ApiFailure(error);
    },
    onSuccess: () => {
      setPassword("");
      setCode("");
      onDone();
    },
  });
  return (
    <div className="form">
      <p>{t`Vul je wachtwoord en de code uit de app opnieuw in. Daarna gaat het verder.`}</p>
      <TextField
        type="password"
        className="field"
        value={password}
        onChange={setPassword}
        isRequired
      >
        <Label>{t`Wachtwoord`}</Label>
        <Input autoComplete="current-password" />
      </TextField>
      <CodeField value={code} onChange={setCode} label={t`Code uit de app`} />
      <ErrorAlert error={confirm.error} />
      <div>
        <Button className="button" isPending={confirm.isPending} onPress={() => confirm.mutate()}>
          {t`Bevestigen`}
        </Button>
      </div>
    </div>
  );
}
