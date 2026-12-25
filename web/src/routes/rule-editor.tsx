import { plural, t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createRoute, Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useId, useRef, useState } from "react";
import { Button, Form, Input, Label, Switch, Text, TextField } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import {
  aiStatusQuery,
  integrationsQuery,
  labelsQuery,
  personsQuery,
  rulesQuery,
  ruleTemplatesQuery,
} from "../api/queries";
import type { components } from "../api/schema";
import { AiPageLink } from "../components/ai-page-link";
import { DocumentTable, typeLabel } from "../components/document-table";
import { Icon } from "../components/icons";
import { ErrorAlert, PageHeader, Shell, usePageTitle } from "../components/page";
import {
  DOCUMENT_TYPES,
  FIELD_OPERATORS,
  FIELDS,
  fieldLabel,
  operatorLabel,
  SOURCES,
  sourceLabel,
} from "../components/rule-sentence";
import { Badge, Loading, MessageBar } from "../components/ui";
import { workspaceRoute } from "./workspace";

type RuleOut = components["schemas"]["RuleOut"];
type RuleBody = components["schemas"]["RuleIn"];
type LabelOut = components["schemas"]["LabelOut"];
type PersonOut = components["schemas"]["PersonOut"];
type RuleTemplate = components["schemas"]["RuleTemplateOut"];
type IntegrationOut = components["schemas"]["IntegrationOut"];

/** `example` and `hint` come from an example rule: what the user types in the blank. */
type ConditionRow = {
  key: number;
  field: string;
  op: string;
  value: string;
  example?: string;
  hint?: string;
};
/**
 * `hint` and `labelName` come from an example rule: what to pick, and a label to offer.
 * `raw` keeps an action of a type this version does not know: it goes back unchanged.
 */
type ActionRow = {
  key: number;
  type: string;
  id: string;
  hint?: string;
  labelName?: string;
  raw?: RuleAction;
};
type RuleAction = components["schemas"]["RuleActionSchema"];

/** "Privé maken": no label or person; only in a rule that applies itself (PB T19). */
const MAKE_PRIVATE = "make_private";
/** "Versturen naar": a Koppeling; only in a rule that applies itself (export-integration S 8.1). */
const SEND_TO = "send_to";
const KNOWN_ACTIONS = ["add_label", "add_addressee", MAKE_PRIVATE, SEND_TO];

/** Whether the row still needs a label, person or Koppeling picked. */
function needsTarget(row: ActionRow): boolean {
  return row.type !== MAKE_PRIVATE && KNOWN_ACTIONS.includes(row.type) && row.id === "";
}

/** `persons` are the active ones; `everyone` also holds the archived, to name a saved value. */
type Choices = {
  labels: LabelOut[];
  persons: PersonOut[];
  everyone: PersonOut[];
  /** Every Koppeling of the workspace; only a working one can be picked. */
  integrations: IntegrationOut[];
};

/** A Koppeling a rule can send to: it works and has consent. */
function sendable(integration: IntegrationOut): boolean {
  return integration.state === "active" && integration.consent_in_force;
}

function integrationOptions(choices: Choices, value: string): Option[] {
  const options = withPrompt(
    choices.integrations
      .filter(sendable)
      .map((integration) => ({ value: integration.id, text: integration.name })),
    value,
    () => t`Kies een koppeling`,
  );
  return withCurrent(options, value, () => {
    const known = choices.integrations.find((integration) => integration.id === value);
    return known ? `${known.name} ${t`(werkt niet)`}` : t`(verwijderd)`;
  });
}

type Option = { value: string; text: string; disabled?: boolean };

/** The current value as an extra option when the list no longer holds it, so what shows is what is saved. */
function withCurrent(options: Option[], value: string, text: () => string): Option[] {
  return value === "" || options.some((option) => option.value === value)
    ? options
    : [...options, { value, text: text() }];
}

/** Without a choice yet, the list starts with a prompt, so no first entry looks chosen. */
function withPrompt(options: Option[], value: string, prompt: () => string): Option[] {
  return value === "" ? [{ value: "", text: prompt(), disabled: true }, ...options] : options;
}

function personOptions(choices: Choices, value: string): Option[] {
  const options = withPrompt(
    choices.persons.map((person) => ({ value: person.id, text: person.display_name })),
    value,
    () => t`Kies een persoon`,
  );
  return withCurrent(options, value, () => {
    const known = choices.everyone.find((person) => person.id === value);
    return known ? `${known.display_name} ${t`(gearchiveerd)`}` : t`(verwijderd)`;
  });
}

function labelOptions(choices: Choices, value: string): Option[] {
  const options = withPrompt(
    choices.labels.map((label) => ({ value: label.id, text: label.name })),
    value,
    () => t`Kies een label`,
  );
  return withCurrent(options, value, () => t`(verwijderd)`);
}

/** The value a condition starts with after its field changed. */
function defaultValue(field: string, op: string, { labels, persons }: Choices): string {
  if (op === "is_empty") return "";
  switch (field) {
    case "document_type":
      return DOCUMENT_TYPES[0] ?? "";
    case "label":
      return labels[0]?.id ?? "";
    case "addressee":
      return persons[0]?.id ?? "";
    case "source":
      return SOURCES[0] ?? "";
    default:
      return "";
  }
}

function defaultAction(type: string, { labels, persons, integrations }: Choices): string {
  if (type === MAKE_PRIVATE) return "";
  if (type === SEND_TO) return integrations.find(sendable)?.id ?? "";
  return type === "add_label" ? (labels[0]?.id ?? "") : (persons[0]?.id ?? "");
}

/** A new action on a type that has choices: a label first, else a person. */
function newAction(choices: Choices): { type: string; id: string } {
  const type =
    choices.labels.length === 0 && choices.persons.length > 0 ? "add_addressee" : "add_label";
  return { type, id: defaultAction(type, choices) };
}

let nextKey = 0;
const newKey = () => {
  nextKey += 1;
  return nextKey;
};

function SelectField({
  label,
  value,
  onChange,
  options,
  describedBy,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Option[];
  describedBy?: string;
}) {
  return (
    <select
      aria-label={label}
      aria-describedby={describedBy}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      {options.map((option) => (
        <option key={option.value} value={option.value} disabled={option.disabled}>
          {option.text}
        </option>
      ))}
    </select>
  );
}

function ConditionEditor({
  row,
  number,
  choices,
  canRemove,
  onChange,
  onRemove,
}: {
  row: ConditionRow;
  number: number;
  choices: Choices;
  canRemove: boolean;
  onChange: (row: ConditionRow) => void;
  onRemove: () => void;
}) {
  const valueOptions: Record<string, Option[]> = {
    document_type: DOCUMENT_TYPES.map((type) => ({ value: type, text: typeLabel(type) })),
    label: labelOptions(choices, row.value),
    addressee: personOptions(choices, row.value),
    source: SOURCES.map((source) => ({ value: source, text: sourceLabel(source) })),
  };
  const options = valueOptions[row.field];
  const hintId = useId();
  const hint = row.hint ? hintId : undefined;
  // A blank of an example rule: the user still has to type it.
  const blank = row.example !== undefined && row.example !== "" && row.value.trim() === "";
  return (
    <fieldset className={blank ? "rule-row rule-row-fill" : "rule-row"}>
      <legend className="visually-hidden">{t`Voorwaarde ${number}`}</legend>
      <SelectField
        label={t`Veld`}
        value={row.field}
        options={FIELDS.map((field) => ({
          value: field,
          text: fieldLabel(field),
          disabled:
            (field === "label" && choices.labels.length === 0) ||
            (field === "addressee" && choices.persons.length === 0),
        }))}
        onChange={(field) => {
          const op = FIELD_OPERATORS[field]?.[0] ?? "";
          // The example's hint was about the old field.
          onChange({ key: row.key, field, op, value: defaultValue(field, op, choices) });
        }}
      />
      <SelectField
        label={t`Vergelijking`}
        value={row.op}
        options={(FIELD_OPERATORS[row.field] ?? []).map((op) => ({
          value: op,
          text: operatorLabel(op),
        }))}
        onChange={(op) => {
          // Only a switch to or from "is leeg" changes what the value can be.
          const value =
            op === "is_empty"
              ? ""
              : row.op === "is_empty"
                ? defaultValue(row.field, op, choices)
                : row.value;
          onChange({ ...row, op, value });
        }}
      />
      {row.op === "is_empty" ? null : options ? (
        <SelectField
          label={t`Waarde`}
          value={row.value}
          options={options}
          describedBy={hint}
          onChange={(value) => onChange({ ...row, value })}
        />
      ) : (
        <TextField
          aria-label={t`Waarde`}
          aria-describedby={hint}
          className="rule-value"
          value={row.value}
          onChange={(value) => onChange({ ...row, value })}
        >
          <Input placeholder={row.example ? t`bijv. ${row.example}` : undefined} />
        </TextField>
      )}
      {blank ? <Badge intent="warning">{t`Vul in`}</Badge> : null}
      <Button
        className="button-text danger"
        aria-label={t`Voorwaarde ${number} verwijderen`}
        isDisabled={!canRemove}
        onPress={onRemove}
      >
        <Icon name="delete" />
        {t`Verwijderen`}
      </Button>
      {row.hint ? (
        <p id={hintId} className="rule-hint">
          {row.hint}
        </p>
      ) : null}
    </fieldset>
  );
}

function ActionEditor({
  workspaceId,
  row,
  number,
  choices,
  canRemove,
  automatic,
  onChange,
  onRemove,
}: {
  workspaceId: string;
  row: ActionRow;
  number: number;
  choices: Choices;
  canRemove: boolean;
  automatic: boolean;
  onChange: (row: ActionRow) => void;
  onRemove: () => void;
}) {
  const queryClient = useQueryClient();
  const isLabel = row.type === "add_label";
  const known = KNOWN_ACTIONS.includes(row.type);
  const hintId = useId();
  const hint = row.hint ? hintId : undefined;
  // An example's label the workspace does not have: offered, never made unasked.
  const missingLabel =
    isLabel &&
    row.id === "" &&
    row.labelName &&
    !choices.labels.some((label) => label.name.toLowerCase() === row.labelName?.toLowerCase())
      ? row.labelName
      : null;
  const createLabel = useMutation({
    mutationFn: async (name: string) => {
      const { data, error } = await api.POST("/api/v1/workspaces/{workspace_id}/labels", {
        params: { path: { workspace_id: workspaceId } },
        body: { name, color: "grey" },
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSuccess: async (label) => {
      // The list must hold the new label before it is picked.
      await queryClient.invalidateQueries({ queryKey: labelsQuery(workspaceId).queryKey });
      onChange({ ...row, id: label.id });
    },
  });
  return (
    <fieldset className={needsTarget(row) ? "rule-row rule-row-fill" : "rule-row"}>
      <legend className="visually-hidden">{t`Actie ${number}`}</legend>
      {known ? (
        <SelectField
          label={t`Actie`}
          value={row.type}
          options={[
            {
              value: "add_label",
              text: t`Label toevoegen`,
              disabled: choices.labels.length === 0,
            },
            {
              value: "add_addressee",
              text: t`Op naam zetten van`,
              disabled: choices.persons.length === 0,
            },
            // Offered only while the rule applies itself; shown when it is already chosen.
            ...(automatic || row.type === MAKE_PRIVATE
              ? [{ value: MAKE_PRIVATE, text: t`Privé maken` }]
              : []),
            // Sending happens only on a rule that applies itself, to a working Koppeling.
            ...(automatic || row.type === SEND_TO
              ? [
                  {
                    value: SEND_TO,
                    text: t`Versturen naar`,
                    disabled: !choices.integrations.some(sendable) && row.type !== SEND_TO,
                  },
                ]
              : []),
          ]}
          onChange={(type) => onChange({ key: row.key, type, id: defaultAction(type, choices) })}
        />
      ) : (
        <p className="rule-hint">{t`Een actie die deze versie van Brievie niet kent. Die blijft zoals hij is.`}</p>
      )}
      {known && row.type === SEND_TO ? (
        <SelectField
          label={t`Koppeling`}
          value={row.id}
          options={integrationOptions(choices, row.id)}
          describedBy={hint}
          onChange={(id) => onChange({ ...row, id })}
        />
      ) : null}
      {known && row.type !== MAKE_PRIVATE && row.type !== SEND_TO ? (
        <SelectField
          label={isLabel ? t`Label` : t`Persoon`}
          value={row.id}
          options={isLabel ? labelOptions(choices, row.id) : personOptions(choices, row.id)}
          describedBy={hint}
          onChange={(id) => onChange({ ...row, id })}
        />
      ) : null}
      {needsTarget(row) ? <Badge intent="warning">{t`Kies`}</Badge> : null}
      {missingLabel ? (
        <Button
          className="button-text"
          isPending={createLabel.isPending}
          onPress={() => createLabel.mutate(missingLabel)}
        >
          <Icon name="add" />
          {t`Label ${missingLabel} maken`}
        </Button>
      ) : null}
      <Button
        className="button-text danger"
        aria-label={t`Actie ${number} verwijderen`}
        isDisabled={!canRemove}
        onPress={onRemove}
      >
        <Icon name="delete" />
        {t`Verwijderen`}
      </Button>
      {row.hint ? (
        <p id={hintId} className="rule-hint">
          {row.hint}
        </p>
      ) : null}
      {createLabel.error ? <ErrorAlert error={createLabel.error} /> : null}
    </fieldset>
  );
}

/** The label an example suggests: the start-set label with its key, else one with its name. */
function suggestedLabel(action: RuleTemplate["actions"][number], labels: LabelOut[]): string {
  if (action.type !== "add_label" || !action.label_key) return "";
  const name = action.label_name.toLowerCase();
  const found =
    labels.find((label) => label.system_key === action.label_key) ??
    labels.find((label) => label.name.toLowerCase() === name);
  return found?.id ?? "";
}

/** The rows an example starts with; a person is always left for the user to pick. */
function templateRows(template: RuleTemplate, choices: Choices) {
  return {
    conditions: template.conditions.map(({ field, op, value, example, hint }) => ({
      key: newKey(),
      field,
      op,
      value,
      example,
      hint,
    })),
    actions: template.actions.map((action) => ({
      key: newKey(),
      type: action.type,
      id: suggestedLabel(action, choices.labels),
      hint: action.hint,
      labelName: action.label_name,
    })),
  };
}

/** Under what the autopilot does with a proposal: that a pause stops it, and where it is set. An
 * answer that failed says nothing: the rule itself does not need the AI. */
function AiOnRules({ workspaceId }: { workspaceId: string }) {
  const status = useQuery(aiStatusQuery(workspaceId));
  return (
    <>
      {status.data?.paused ? (
        <p className="switch-hint">
          {t`De AI staat op pauze. Zolang dat zo is, blijft een voorstel van een regel een voorstel. Een regel die automatisch werkt, blijft werken.`}
        </p>
      ) : null}
      <p className="switch-hint">
        <AiPageLink workspaceId={workspaceId} />
      </p>
    </>
  );
}

function RuleForm({
  workspaceId,
  rule,
  template,
  choices,
  justCreated,
}: {
  workspaceId: string;
  rule: RuleOut | null;
  /** A new rule started from this example: filled in, nothing saved yet. */
  template: RuleTemplate | null;
  choices: Choices;
  /** The page was opened by the first save of this rule: its "apply to existing post" offer stays. */
  justCreated: boolean;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const start = template && !rule ? templateRows(template, choices) : null;
  const [name, setName] = useState(rule?.name ?? template?.name ?? "");
  const [match, setMatch] = useState(rule?.match ?? template?.match ?? "all");
  const [mode, setMode] = useState(rule?.mode ?? template?.mode ?? "propose");
  const [active, setActive] = useState(rule?.active ?? true);
  const [stop, setStop] = useState(rule?.stop ?? false);
  const [conditions, setConditions] = useState<ConditionRow[]>(
    rule
      ? rule.conditions.map((condition) => ({ key: newKey(), ...condition }))
      : (start?.conditions ?? [{ key: newKey(), field: "text", op: "contains_word", value: "" }]),
  );
  const [actions, setActions] = useState<ActionRow[]>(
    rule
      ? rule.actions.map((action) => ({
          key: newKey(),
          type: action.type,
          id:
            (action.type === "add_label"
              ? action.label_id
              : action.type === SEND_TO
                ? action.integration_id
                : action.person_id) ?? "",
          raw: KNOWN_ACTIONS.includes(action.type) ? undefined : action,
        }))
      : (start?.actions ?? [{ key: newKey(), ...newAction(choices) }]),
  );
  // A rule that was just created is changed, not created again, by the next save.
  const [savedId, setSavedId] = useState<string | null>(rule?.id ?? null);
  const [savedActive, setSavedActive] = useState<boolean | null>(
    justCreated && rule ? rule.active : null,
  );
  const [running, setRunning] = useState(false);
  // The form as it was last saved (or loaded): a test result can be applied to chosen
  // letters only while the form is still that saved rule.
  const [savedKey, setSavedKey] = useState<string | null>(null);
  // The letters of the test result that are ticked.
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set());
  const [chosenRunning, setChosenRunning] = useState(false);
  // The flag has done its job (the offer is in state): a reload must not show the offer again.
  // biome-ignore lint/correctness/useExhaustiveDependencies: once, on mount.
  useEffect(() => {
    if (!justCreated || !rule) return;
    void navigate({
      to: "/w/$workspaceId/automatisering/$ruleId",
      params: { workspaceId, ruleId: rule.id },
      search: {},
      replace: true,
    });
  }, []);

  function body(): RuleBody {
    return {
      name: name.trim(),
      active,
      mode,
      stop,
      match,
      conditions: conditions.map(({ field, op, value }) => ({ field, op, value })),
      actions: actions.map((action): RuleAction => {
        if (action.raw) return action.raw;
        if (action.type === MAKE_PRIVATE)
          return { type: action.type, label_id: null, person_id: null };
        if (action.type === SEND_TO)
          return { type: action.type, label_id: null, person_id: null, integration_id: action.id };
        return action.type === "add_label"
          ? { type: action.type, label_id: action.id }
          : { type: action.type, person_id: action.id };
      }),
    };
  }

  const [blocked, setBlocked] = useState<string | null>(null);
  // A rule that only proposes cannot make a letter private (the server refuses it too).
  const privateNeedsAuto = mode !== "auto" && actions.some((row) => row.type === MAKE_PRIVATE);
  // Sending, too, happens only on a rule that applies itself (the server refuses it too).
  const sendNeedsAuto = mode !== "auto" && actions.some((row) => row.type === SEND_TO);

  /** Whether the form can go to the server; else why not, as a sentence. */
  function check(): boolean {
    if (privateNeedsAuto || sendNeedsAuto) return false;
    const empty =
      conditions.some(
        (row) =>
          (row.field === "label" || (row.field === "addressee" && row.op !== "is_empty")) &&
          row.value === "",
      ) || actions.some(needsTarget);
    if (choices.labels.length === 0 && choices.persons.length === 0) {
      setBlocked(t`Maak eerst een label of voeg een persoon toe.`);
      return false;
    }
    if (empty) {
      setBlocked(t`Kies bij elke voorwaarde en actie een label of persoon.`);
      return false;
    }
    setBlocked(null);
    return true;
  }

  const save = useMutation({
    mutationFn: async () => {
      const payload = body();
      const path = { workspace_id: workspaceId };
      const { data, error } = savedId
        ? await api.PUT("/api/v1/workspaces/{workspace_id}/rules/{rule_id}", {
            params: { path: { ...path, rule_id: savedId } },
            body: payload,
          })
        : await api.POST("/api/v1/workspaces/{workspace_id}/rules", {
            params: { path },
            body: payload,
          });
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSuccess: async (saved) => {
      setSavedId(saved.id);
      setSavedActive(saved.active);
      setSavedKey(JSON.stringify(body()));
      setRunning(false);
      await queryClient.invalidateQueries({ queryKey: rulesQuery(workspaceId).queryKey });
      // A reload must not show an empty form, and a second save must change this rule.
      if (!rule) {
        await navigate({
          to: "/w/$workspaceId/automatisering/$ruleId",
          params: { workspaceId, ruleId: saved.id },
          replace: true,
          search: { opgeslagen: true },
        });
      }
    },
  });

  // Whether the last test left letters out; it outlives `test.reset()` on save.
  const [limited, setLimited] = useState(false);
  const test = useMutation({
    mutationFn: async () => {
      const { data, error } = await api.POST("/api/v1/workspaces/{workspace_id}/rules/test", {
        params: { path: { workspace_id: workspaceId } },
        body: body(),
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSuccess: (data) => {
      setLimited(data.total_count > data.checked_count);
      setChosen(new Set(data.documents.map((document) => document.id)));
      setChosenRunning(false);
    },
  });

  const run = useMutation({
    mutationFn: async () => {
      if (!savedId) return;
      const { error } = await api.POST("/api/v1/workspaces/{workspace_id}/rules/{rule_id}/run", {
        params: { path: { workspace_id: workspaceId, rule_id: savedId } },
      });
      if (error !== undefined) throw new ApiFailure(error);
    },
    onSuccess: () => setRunning(true),
  });

  const runChosen = useMutation({
    mutationFn: async () => {
      if (!savedId) return;
      const { error } = await api.POST(
        "/api/v1/workspaces/{workspace_id}/rules/{rule_id}/run-on-documents",
        {
          params: { path: { workspace_id: workspaceId, rule_id: savedId } },
          body: { document_ids: [...chosen] },
        },
      );
      if (error !== undefined) throw new ApiFailure(error);
    },
    onSuccess: () => setChosenRunning(true),
  });

  // A result belongs to the form it tested: any edit makes it stale.
  const formKey = JSON.stringify(body());
  // biome-ignore lint/correctness/useExhaustiveDependencies: once, on mount: the loaded rule.
  useEffect(() => {
    if (rule) setSavedKey(formKey);
  }, []);
  const canApplyChosen = savedId !== null && savedKey === formKey && active;
  const { reset: resetTest } = test;
  const { reset: resetChosenRun } = runChosen;
  // biome-ignore lint/correctness/useExhaustiveDependencies: the key is the trigger.
  useEffect(() => {
    resetTest();
    resetChosenRun();
    setChosenRunning(false);
    setBlocked(null);
    setLimited(false);
  }, [formKey, resetTest, resetChosenRun]);

  const resultRef = useRef<HTMLElement>(null);
  const hasResult = test.data !== undefined;
  useEffect(() => {
    if (hasResult && typeof resultRef.current?.scrollIntoView === "function") {
      resultRef.current.scrollIntoView({ block: "nearest" });
    }
  }, [hasResult]);

  const params = { workspaceId };
  const formId = useId();
  const templateTitle = template?.title ?? "";
  const matched = test.data?.matched_count ?? 0;
  const checked = test.data?.checked_count ?? 0;
  const total = test.data?.total_count ?? 0;

  return (
    <Form
      className="form rule-form"
      onSubmit={(event) => {
        event.preventDefault();
        test.reset();
        run.reset();
        setSavedActive(null);
        if (check()) save.mutate();
      }}
    >
      {template && !rule ? (
        <section
          className="panel panel-pad template-intro"
          aria-label={t`Voorbeeld: ${templateTitle}`}
        >
          <h2>{template.title}</h2>
          <p>{template.description}</p>
          {template.tip ? <p className="muted">{template.tip}</p> : null}
          <p>
            {t`Vul de gemarkeerde delen in. Met Test op bestaande post zie je welke brieven de regel zou raken. Er wordt niets opgeslagen tot je op Opslaan drukt.`}
          </p>
        </section>
      ) : null}

      <div className="builder-section">
        <TextField className="field" value={name} onChange={setName} isRequired maxLength={100}>
          <Label>{t`Naam`}</Label>
          <Input />
          <Text slot="description">{t`Alleen om de regel terug te vinden.`}</Text>
        </TextField>
      </div>

      <section className="builder-section" aria-labelledby={`${formId}-if`}>
        <h2 id={`${formId}-if`} className="builder-title">
          {t`Voorwaarden`}
        </h2>
        <p className="builder-hint">
          {t`Waar moet een brief aan voldoen? De tekst zoekt in de hele brief: ook een brief die het woord alleen noemt, past. De afzender en het soort post zijn preciezer; die zijn bekend als de AI de brief heeft gelezen, of zodra jij hem bevestigt.`}
        </p>
        <div className="rule-match">
          <span>{t`Als`}</span>
          <SelectField
            label={t`Hoeveel voorwaarden moeten kloppen`}
            value={match}
            options={[
              { value: "all", text: t`alle` },
              { value: "any", text: t`een van` },
            ]}
            onChange={setMatch}
          />
          <span>{t`deze voorwaarden kloppen`}</span>
        </div>
        {conditions.map((row, index) => (
          <ConditionEditor
            key={row.key}
            row={row}
            number={index + 1}
            choices={choices}
            canRemove={conditions.length > 1}
            onChange={(next) =>
              setConditions(conditions.map((other) => (other.key === row.key ? next : other)))
            }
            onRemove={() => setConditions(conditions.filter((other) => other.key !== row.key))}
          />
        ))}
        <Button
          className="button-text"
          isDisabled={conditions.length >= 20}
          onPress={() =>
            setConditions([
              ...conditions,
              { key: newKey(), field: "text", op: "contains_word", value: "" },
            ])
          }
        >
          <Icon name="add" />
          {t`Voorwaarde toevoegen`}
        </Button>
      </section>

      <section className="builder-section" aria-labelledby={`${formId}-then`}>
        <h2 id={`${formId}-then`} className="builder-title">
          {t`Acties`}
        </h2>
        <p className="builder-hint">
          {t`Wat er gebeurt met een brief die past: een label erop, of op naam van een persoon.`}
        </p>
        <p className="rule-then">{t`Dan`}</p>
        {actions.map((row, index) => (
          <ActionEditor
            key={row.key}
            workspaceId={workspaceId}
            row={row}
            number={index + 1}
            choices={choices}
            canRemove={actions.length > 1}
            automatic={mode === "auto"}
            onChange={(next) =>
              setActions(actions.map((other) => (other.key === row.key ? next : other)))
            }
            onRemove={() => setActions(actions.filter((other) => other.key !== row.key))}
          />
        ))}
        <Button
          className="button-text"
          isDisabled={actions.length >= 10}
          onPress={() => setActions([...actions, { key: newKey(), ...newAction(choices) }])}
        >
          <Icon name="add" />
          {t`Actie toevoegen`}
        </Button>
      </section>

      <section className="builder-section rule-switches" aria-labelledby={`${formId}-settings`}>
        <h2 id={`${formId}-settings`} className="builder-title">
          {t`Instellingen`}
        </h2>
        <Switch
          className="switch"
          isSelected={mode === "auto"}
          onChange={(on) => setMode(on ? "auto" : "propose")}
          aria-describedby={`${formId}-mode-hint ${formId}-mode-autopilot`}
        >
          <span className="switch-track" aria-hidden="true" />
          {t`Automatisch toepassen`}
        </Switch>
        <p id={`${formId}-mode-hint`} className="switch-hint">
          {t`Aan: de regel zet het label of de naam er altijd zelf op. Uit: de regel doet een voorstel dat jij bevestigt.`}
        </p>
        <p id={`${formId}-mode-autopilot`} className="switch-hint">
          {t`Staat bij AI en privacy 'Brieven zelf onder personen en labels zetten' aan? Dan zet Brievie een voorgesteld label er toch zelf op als de regel het woord in de afzender of bovenaan de brief vond, of als de AI zeker is van hetzelfde label. Staat het woord alleen verderop en is de AI niet zeker? Dan blijft het een voorstel.`}
        </p>
        <AiOnRules workspaceId={workspaceId} />
        <Switch className="switch" isSelected={stop} onChange={setStop}>
          <span className="switch-track" aria-hidden="true" />
          {t`Stop daarna met de volgende regels`}
        </Switch>
        <p className="switch-hint">{t`Aan: de regels hieronder slaan een brief over die bij deze past.`}</p>
        <Switch className="switch" isSelected={active} onChange={setActive}>
          <span className="switch-track" aria-hidden="true" />
          {t`Actief`}
        </Switch>
        <p className="switch-hint">{t`Uit: de regel doet niets, maar blijft bewaard.`}</p>
      </section>

      {choices.labels.length === 0 ? (
        <MessageBar intent="info">{t`Maak eerst een label.`}</MessageBar>
      ) : null}
      {choices.persons.length === 0 ? (
        <MessageBar intent="info">{t`Voeg eerst een persoon toe.`}</MessageBar>
      ) : null}
      {privateNeedsAuto ? (
        <MessageBar intent="error" role="alert">
          {t`Privé maken kan alleen in een regel die automatisch werkt. Zet Automatisch toepassen aan, of haal de actie weg.`}
        </MessageBar>
      ) : null}
      {sendNeedsAuto ? (
        <MessageBar intent="error" role="alert">
          {t`Versturen kan alleen in een regel die automatisch werkt. Zet Automatisch toepassen aan, of haal de actie weg.`}
        </MessageBar>
      ) : null}
      {actions.some((row) => row.type === SEND_TO) ? (
        <MessageBar intent="info">
          {t`Brievie verstuurt een brief pas als iemand hem heeft bevestigd, of als je de regel zelf op bestaande post toepast. Een privébrief en een brief die de AI zelf bevestigde, gaan nooit weg.`}
        </MessageBar>
      ) : null}
      {blocked ? (
        <MessageBar intent="error" role="alert">
          {blocked}
        </MessageBar>
      ) : null}
      <ErrorAlert error={save.error ?? test.error ?? run.error ?? runChosen.error} />

      <div className="form-actions">
        <Button
          type="submit"
          className="button"
          isPending={save.isPending}
          isDisabled={privateNeedsAuto}
        >
          <Icon name="save" />
          {t`Opslaan`}
        </Button>
        <Button
          className="button secondary"
          isPending={test.isPending}
          onPress={() => {
            save.reset();
            if (check()) test.mutate();
          }}
        >
          <Icon name="beaker" />
          {t`Test op bestaande post`}
        </Button>
        <Link to="/w/$workspaceId/automatisering" params={params} className="button-text">
          {t`Terug naar de regels`}
        </Link>
      </div>

      {test.data ? (
        <section
          ref={resultRef}
          className="test-result"
          role="status"
          aria-label={t`Uitkomst van de test`}
        >
          <p className="test-result-count">
            {plural(matched, {
              one: `# van de nieuwste ${checked} brieven past`,
              other: `# van de nieuwste ${checked} brieven passen`,
            })}
          </p>
          {total > checked ? <p className="muted">{t`Je hebt ${total} brieven`}</p> : null}
          {savedId ? null : <p className="muted">{t`Er is nog niets opgeslagen.`}</p>}
          <DocumentTable
            workspaceId={workspaceId}
            documents={test.data.documents}
            persons={choices.everyone}
            labels={choices.labels}
            caption={t`Brieven die passen`}
            empty={t`Geen brieven passen.`}
            fragment={
              canApplyChosen
                ? (document) => {
                    const sender = document.sender || t`Onbekende afzender`;
                    return (
                      <input
                        type="checkbox"
                        aria-label={t`Kies brief van ${sender}`}
                        checked={chosen.has(document.id)}
                        disabled={chosenRunning}
                        onChange={(event) => {
                          const next = new Set(chosen);
                          if (event.currentTarget.checked) next.add(document.id);
                          else next.delete(document.id);
                          setChosen(next);
                        }}
                      />
                    );
                  }
                : undefined
            }
          />
          {test.data.documents.length === 0 ? null : canApplyChosen ? (
            chosenRunning ? (
              <MessageBar intent="info" role="status">
                {t`Bezig. Je ziet het resultaat bij de brieven zelf.`}
              </MessageBar>
            ) : (
              <Button
                className="button"
                isPending={runChosen.isPending}
                isDisabled={chosen.size === 0}
                onPress={() => {
                  runChosen.reset();
                  runChosen.mutate();
                }}
              >
                <Icon name="play" />
                {plural(chosen.size, {
                  one: "Toepassen op # gekozen brief",
                  other: "Toepassen op # gekozen brieven",
                })}
              </Button>
            )
          ) : (
            <p className="muted">
              {t`Sla de regel op en zet hem aan om hem op gekozen brieven toe te passen.`}
            </p>
          )}
        </section>
      ) : null}

      {savedActive === true ? (
        <section
          className="panel panel-pad apply-offer"
          aria-label={t`Toepassen op bestaande post`}
        >
          <h2>{t`Toepassen op bestaande post?`}</h2>
          <p>
            {limited
              ? t`De regel wordt op al je post toegepast, niet alleen op de nieuwste 500.`
              : t`De regel wordt op al je post toegepast.`}
          </p>
          {running ? (
            <MessageBar intent="info" role="status">
              {t`Bezig. Je ziet het resultaat bij de brieven zelf.`}
            </MessageBar>
          ) : (
            <Button
              className="button"
              isPending={run.isPending}
              onPress={() => {
                run.reset();
                run.mutate();
              }}
            >
              <Icon name="play" />
              {t`Toepassen`}
            </Button>
          )}
        </section>
      ) : null}
      {savedActive === false ? (
        <MessageBar intent="success" role="status">
          {t`De regel is opgeslagen.`}
        </MessageBar>
      ) : null}
    </Form>
  );
}

function RuleEditorPage({
  ruleId,
  justCreated,
  templateKey,
}: {
  ruleId: string | null;
  justCreated: boolean;
  /** A new rule from this example (`?voorbeeld=`). */
  templateKey?: string;
}) {
  const { workspace } = (ruleId ? ruleRoute : newRuleRoute).useRouteContext();
  usePageTitle(ruleId ? t`Regel wijzigen` : t`Nieuwe regel`);
  const canEdit = workspace.role === "admin";
  // Only an admin gets the form; a viewer may not even read the rules (403).
  const rules = useQuery({ ...rulesQuery(workspace.id), enabled: canEdit });
  const labels = useQuery({ ...labelsQuery(workspace.id), enabled: canEdit });
  const persons = useQuery({ ...personsQuery(workspace.id), enabled: canEdit });
  // Koppelingen for "Versturen naar"; without them (or on an error) the action is not offered.
  const integrations = useQuery({ ...integrationsQuery(workspace.id), enabled: canEdit });
  const fromTemplate = !ruleId && templateKey !== undefined;
  const templates = useQuery({
    ...ruleTemplatesQuery(workspace.id),
    enabled: canEdit && fromTemplate,
  });
  const rule = ruleId ? rules.data?.find((candidate) => candidate.id === ruleId) : undefined;
  const template = fromTemplate
    ? (templates.data?.find((candidate) => candidate.key === templateKey) ?? null)
    : null;
  const ready =
    rules.data &&
    labels.data &&
    persons.data &&
    (integrations.data || integrations.isError) &&
    (!fromTemplate || templates.data);

  return (
    <Shell workspace={workspace}>
      <PageHeader
        title={ruleId ? t`Regel wijzigen` : t`Nieuwe regel`}
        breadcrumb={{
          to: "/w/$workspaceId/automatisering",
          params: { workspaceId: workspace.id },
          label: t`Automatisering`,
        }}
      />
      {canEdit ? null : (
        <MessageBar intent="info">{t`Alleen een beheerder kan regels wijzigen.`}</MessageBar>
      )}
      {canEdit && !ready ? <Loading /> : null}
      <ErrorAlert error={rules.error ?? labels.error ?? persons.error ?? templates.error} />
      {canEdit && ready && fromTemplate && !template ? (
        <MessageBar intent="info">{t`Dit voorbeeld bestaat niet (meer).`}</MessageBar>
      ) : null}
      {canEdit && ready && ruleId && !rule ? (
        <MessageBar intent="error" role="alert">
          {t`Deze regel bestaat niet (meer).`}
        </MessageBar>
      ) : null}
      {canEdit && ready && (!ruleId || rule) ? (
        <RuleForm
          key={ruleId ?? `new-${template?.key ?? ""}`}
          workspaceId={workspace.id}
          rule={rule ?? null}
          template={template}
          justCreated={justCreated}
          choices={{
            labels: labels.data ?? [],
            persons: (persons.data ?? []).filter((person) => !person.archived),
            everyone: persons.data ?? [],
            integrations: integrations.data ?? [],
          }}
        />
      ) : null}
    </Shell>
  );
}

export const newRuleRoute = createRoute({
  getParentRoute: () => workspaceRoute,
  path: "automatisering/nieuw",
  // `voorbeeld`: the key of the example rule the form starts from.
  validateSearch: (search: Record<string, unknown>): { voorbeeld?: string } =>
    typeof search.voorbeeld === "string" && search.voorbeeld !== ""
      ? { voorbeeld: search.voorbeeld }
      : {},
  component: function NewRulePage() {
    const { voorbeeld } = newRuleRoute.useSearch();
    return <RuleEditorPage ruleId={null} justCreated={false} templateKey={voorbeeld} />;
  },
});

export const ruleRoute = createRoute({
  getParentRoute: () => workspaceRoute,
  path: "automatisering/$ruleId",
  // `opgeslagen`: the page was reached by the first save of a new rule.
  validateSearch: (search: Record<string, unknown>): { opgeslagen?: true } =>
    search.opgeslagen === true || search.opgeslagen === "true" ? { opgeslagen: true } : {},
  component: function RuleRoutePage() {
    const { ruleId } = ruleRoute.useParams();
    const { opgeslagen } = ruleRoute.useSearch();
    return <RuleEditorPage ruleId={ruleId} justCreated={opgeslagen === true} />;
  },
});
