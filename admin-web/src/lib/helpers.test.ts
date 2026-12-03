import { describe, expect, it } from "vitest";
import { parseNullableImpact, taxonomyLabel } from "./helpers";

describe("parseNullableImpact", () => {
  it.each([["", null], ["0", 0], ["3", 3]])("convertit %j en %j", (input, expected) => {
    expect(parseNullableImpact(input as string)).toBe(expected);
  });
});

describe("taxonomyLabel", () => {
  it("traduit les catégories et sous-catégories connues en français", () => {
    expect(taxonomyLabel("ARMED_CONFLICT")).toBe("Conflit armé");
    expect(taxonomyLabel("KIDNAPPING")).toBe("Enlèvement");
  });
});
