import { useEffect, useEffectEvent, useRef, useState } from "react";

/** One press on a switch that saves at once. */
type Press<Name extends string> = { name: Name; on: boolean };

/**
 * Saves presses on switches one after the other: a press during a save waits for it, so none is
 * lost without a word. `save` calls `done` once, with whether it was saved without a question.
 * After anything else (a question, a refusal, an error) the waiting presses are dropped and
 * named in `dropped`: they were made on what the page showed before that. The one
 * exception: a press that still waits when the page is left is lost, and nothing says so.
 */
export function useSaveQueue<Name extends string, Item extends Press<Name>>(
  save: (item: Item, done: (saved: boolean) => void) => void,
) {
  const [active, setActive] = useState(false);
  const [waiting, setWaiting] = useState<Item[]>([]);
  const [dropped, setDropped] = useState<Name[]>([]);
  const wentWell = useRef(true);

  function run(item: Item) {
    wentWell.current = false;
    setActive(true);
    save(item, (saved) => {
      wentWell.current = saved;
      setActive(false);
    });
  }

  const goOn = useEffectEvent(() => {
    const [next, ...later] = waiting;
    if (!next) return;
    if (wentWell.current) {
      setWaiting(later);
      run(next);
    } else {
      setWaiting([]);
      setDropped(waiting.map((item) => item.name));
    }
  });
  useEffect(() => {
    if (!active && waiting.length > 0) goOn();
  }, [active, waiting]);

  return {
    press(item: Item) {
      setDropped([]);
      if (!active && waiting.length === 0) run(item);
      // The last press on a switch counts.
      else setWaiting((list) => [...list.filter(({ name }) => name !== item.name), item]);
    },
    /** How a waiting switch was pressed; undefined when it does not wait. */
    waitingFor: (name: Name) => waiting.find((item) => item.name === name)?.on,
    isSaving: active || waiting.length > 0,
    dropped,
  };
}
