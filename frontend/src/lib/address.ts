// What the address of a page says. Anyone can type anything there.

/** One of the known names, or nothing. */
export function oneOf<Name extends string>(
  names: Record<Name, string>,
  value: unknown,
): Name | undefined {
  return typeof value === "string" && Object.hasOwn(names, value) ? (value as Name) : undefined;
}

export function numberIn(value: unknown, smallest: number): number | undefined {
  return Number.isInteger(value) && Number(value) >= smallest ? Number(value) : undefined;
}

/** Nothing for the first page, because that is where a list begins. */
export function pageIn(value: unknown): number | undefined {
  return numberIn(value, 2);
}
