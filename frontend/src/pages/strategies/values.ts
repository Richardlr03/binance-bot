import type { SettingField, SettingValue } from "../../api/strategies";

/** What the file calls a setting. Its bare name, when the file does not have it any more. */
export function labelOf(name: string, fields: SettingField[] = []): string {
  return fields.find((field) => field.name === name)?.label ?? name;
}

export function written(value: SettingValue): string {
  if (value === null || value === "") return "None";
  return typeof value === "boolean" ? (value ? "Yes" : "No") : `${value}`;
}
