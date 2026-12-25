import { type ReactNode, useId } from "react";
import { Switch } from "react-aria-components";
import { Icon, type IconName } from "./icons";

/**
 * One choice of "AI en privacy" that saves at once, with its hint as the description. It is
 * never disabled while it saves, or the focus would be lost: the caller leaves out a change
 * that comes meanwhile. `isDisabled` is for a choice that cannot be made.
 */
export function AiToggle({
  label,
  hint,
  isSelected,
  isDisabled = false,
  onChange,
}: {
  label: string;
  hint?: string;
  isSelected: boolean;
  isDisabled?: boolean;
  onChange: (on: boolean) => void;
}) {
  const hintId = useId();
  return (
    <div>
      <Switch
        className="switch"
        isSelected={isSelected}
        isDisabled={isDisabled}
        onChange={onChange}
        aria-describedby={hint ? hintId : undefined}
      >
        <span className="switch-track" aria-hidden="true" />
        {label}
      </Switch>
      {hint ? (
        <p id={hintId} className="switch-hint">
          {hint}
        </p>
      ) : null}
    </div>
  );
}

/** A list of `AiFact`s. */
export function AiFacts({ children }: { children: ReactNode }) {
  return <ul className="plain-list ai-facts">{children}</ul>;
}

/** Something that is fixed (`icon`: a lock), or that only an administrator can change: its name,
 * how it stands in words, and what that means. */
export function AiFact({
  name,
  value,
  icon,
  children,
}: {
  name: string;
  value: string;
  icon?: IconName;
  children?: ReactNode;
}) {
  return (
    <li className="ai-fact">
      <span className="ai-fact-name">{name}</span>
      <span className="ai-fact-value">
        {icon ? <Icon name={icon} /> : null}
        {value}
      </span>
      {children ? <div className="ai-fact-more">{children}</div> : null}
    </li>
  );
}
