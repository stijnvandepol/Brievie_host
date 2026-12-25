import { t } from "@lingui/core/macro";
import { useEffect, useRef, useState } from "react";
import {
  Button,
  ComboBox,
  Input,
  Label,
  ListBox,
  ListBoxItem,
  Popover,
} from "react-aria-components";
import { normaliseName } from "../names";
import { Icon } from "./icons";

/** `mark` is shown behind the name and is no part of it. */
export type NameOption = { id: string; name: string; mark?: string };

/** Suggestions only for what is typed; the button and the arrows show them all. */
function suggests(name: string, typed: string): boolean {
  const wanted = normaliseName(typed);
  return wanted !== "" && normaliseName(name).includes(wanted);
}

/**
 * One field that adds a name to a list: a suggestion adds it at once, and the field is empty
 * again and keeps the focus for the next one. With `onType` any other text can be added too, by
 * Enter or the button; it answers whether that worked, and if not the text comes back. Without
 * it, Enter on a text that is not exactly one of the names keeps the text and calls `onUnknown`.
 * Leaving the field adds nothing and keeps the text; it calls `onUnknown` too.
 */
export function NameAdder({
  label,
  hintId,
  options,
  onPick,
  onType,
  onUnknown,
}: {
  label: string;
  /** The text that explains the list. */
  hintId: string;
  options: NameOption[];
  onPick: (option: NameOption) => void;
  onType?: (text: string) => Promise<boolean>;
  onUnknown?: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [text, setText] = useState("");
  // On its way out by Tab or a click: the combo box then chooses what the arrows were on, or
  // empties the field.
  const leaving = useRef(false);
  // Chosen for one moment only: the list of suggestions closes on that.
  const [picked, setPicked] = useState<string | null>(null);
  useEffect(() => {
    if (picked !== null) setPicked(null);
  }, [picked]);

  function pick(option: NameOption) {
    setPicked(option.id);
    setText("");
    onPick(option);
  }

  async function submit() {
    const typed = text;
    if (normaliseName(typed) === "") return;
    if (!onType) {
      const [only, another] = options.filter(
        ({ name }) => normaliseName(name) === normaliseName(typed),
      );
      if (only && !another) {
        pick(only);
        return;
      }
      // The field was just emptied by the same Enter (`onChange` without a choice).
      setText(typed);
      onUnknown?.();
      return;
    }
    setText("");
    if (!(await onType(typed))) setText((now) => (now === "" ? typed : now));
  }

  return (
    <div className="name-adder">
      <ComboBox
        className="field name-adder-field"
        aria-describedby={hintId}
        allowsCustomValue={onType !== undefined}
        defaultItems={options}
        defaultFilter={suggests}
        inputValue={text}
        onInputChange={setText}
        value={picked}
        onFocus={() => {
          leaving.current = false;
        }}
        onBlur={() => {
          leaving.current = true;
          if (normaliseName(text) !== "") onUnknown?.();
        }}
        onChange={(key) => {
          if (leaving.current) return;
          const option = options.find(({ id }) => id === key);
          if (option) pick(option);
          // Left without a choice: a text that is no suggestion means nothing here.
          else if (!onType) setText("");
        }}
        onKeyDown={(event) => {
          // With a suggestion in focus Enter chooses that one.
          const choosing = input.current?.hasAttribute("aria-activedescendant");
          if (event.key === "Enter" && !choosing) void submit();
        }}
      >
        <Label>{label}</Label>
        <div className="name-adder-box">
          <Input
            ref={input}
            onKeyDownCapture={(event) => {
              leaving.current = event.key === "Tab";
            }}
          />
          <Button className="name-adder-open">
            <Icon name="chevronDown" />
          </Button>
        </div>
        <Popover className="picker-popover">
          <ListBox<NameOption> className="picker-list">
            {(option) => (
              <ListBoxItem
                id={option.id}
                textValue={option.name}
                className="picker-option single-option"
              >
                {option.mark ? `${option.name} ${option.mark}` : option.name}
              </ListBoxItem>
            )}
          </ListBox>
        </Popover>
      </ComboBox>
      {onType ? (
        <Button
          className="button secondary"
          onPress={() => {
            input.current?.focus();
            void submit();
          }}
        >
          {t`Toevoegen`}
        </Button>
      ) : null}
    </div>
  );
}
