import React from "react";

export function Keycaps({ keys }: { keys: string[] }) {
  return (
    <span
      className={keys.includes("then") ? "keycaps keycaps-chord" : "keycaps"}
      aria-label={keys.join(" ").replaceAll(" then ", ", ")}
    >
      {keys.map((key, index) =>
        key === "then" ? (
          <span aria-hidden="true" key={index}>
            ·
          </span>
        ) : (
          <kbd key={index} className={key.length > 1 ? "keycap-wide" : undefined}>
            {key}
          </kbd>
        ),
      )}
    </span>
  );
}
