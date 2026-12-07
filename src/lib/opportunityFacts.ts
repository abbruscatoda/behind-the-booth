export type PriceOption = {
  label: string; amount: number; kind: "booth" | "application" | "addon";
  unit: "day" | "event" | "season" | "program" | "application";
  conditions: string; applicable: boolean; unavailable?: boolean; source_url: string;
};
type FieldProof = {summary: string; source_url: string};
export type OpportunityFieldFacts = {
  checked_at?: string;
  pricing?: FieldProof & {status: "options" | "unconfirmed" | "varies_by_event"};
  pricing_options?: PriceOption[];
  application_fee?: FieldProof & {status: "confirmed" | "options" | "not_listed" | "access_limited"; amount?: number};
  deadline?: FieldProof & {status: "date_only" | "rolling" | "not_listed" | "access_limited"; date?: string; early_close?: boolean};
  categories?: string[];
  restrictions?: string[];
  requirements?: FieldProof;
  application_access?: string;
};
export type FactListing = {field_facts?: OpportunityFieldFacts; application_fee?: number | null; booth_fee?: number | null; fee_notes?: string; source_url?: string};
export const moneyAmount = (n: number) => new Intl.NumberFormat("en-US", {style:"currency",currency:"USD",minimumFractionDigits:0,maximumFractionDigits:2}).format(n);
/** Read explicit, distinct booth-size pairs in previously reviewed fee notes.
 * Never treat arbitrary dollar amounts, fees or optional extras as booth prices.
 */
export function legacyBoothOptions(item: FactListing): PriceOption[] {
  if (item.field_facts?.pricing_options?.some(option=>option.kind==="booth")) return [];
  const rows: PriceOption[]=[];
  const pattern=/^(?:(?:Table options|Booth options|Booth fees):\s*)?((?:half |full |single |double |standard )?(?:table(?: spaces?)?|booth|stall)|\d{1,2}\s*[′'’]?\s*[x×]\s*\d{1,2}\s*[′'’]?(?:\s+(?:mega corner|corner|space|booth|tent))?)\s*:?\s*\$([\d,]+(?:\.\d{1,2})?)\s*$/i;
  for (const clause of (item.fee_notes ?? "").split(/;|\n|\.\s+(?=[A-Z])/)) {
    const match=pattern.exec(clause.trim().replace(/\.$/,""));
    if (!match) continue;
    const amount=Number(match[2].replaceAll(",",""));
    if (!Number.isFinite(amount)||amount<0||amount>20000) continue;
    rows.push({label:match[1],amount,kind:"booth",unit:"event",conditions:"",applicable:true,source_url:item.source_url??""});
  }
  if (rows.length<2 || new Set(rows.map(row=>row.label.toLowerCase())).size!==rows.length ||
    (item.booth_fee != null && !rows.some(row=>row.amount===Number(item.booth_fee)))) return [];
  return rows;
}
export function publishedPriceOptions(item: FactListing, kind: PriceOption["kind"]): PriceOption[] {
  const options=(item.field_facts?.pricing_options ?? []).filter(option => option.kind === kind && option.applicable === true && Number.isFinite(option.amount) && option.amount >= 0);
  return options.length || kind!=="booth" ? options : legacyBoothOptions(item);
}
export function applicationFeePresentation(item: FactListing) {
  const options = publishedPriceOptions(item,"application");
  const annual = /application fee[^.]{0,100}(?:once annually|once per year|one time each year)/i.test(item.fee_notes??"") ? "Paid once per year." : "";
  if (options.length) {
    const amounts = options.map(option => option.amount), min = Math.min(...amounts), max = Math.max(...amounts);
    return {value: min === max ? moneyAmount(min) : `${moneyAmount(min)}–${moneyAmount(max)}`,note: [...options.map(option => option.conditions || `${option.label}: ${moneyAmount(option.amount)}`),annual].filter(Boolean).join(" · ")};
  }
  const field=item.field_facts?.application_fee;
  if (field?.status === "confirmed" && typeof field.amount === "number" && Number.isFinite(field.amount) && field.amount >= 0) return {value:moneyAmount(field.amount),note:[field.summary,annual].filter(Boolean).join(" ")};
  if (item.application_fee != null) return {value: moneyAmount(Number(item.application_fee)),note:annual};
  return {value:field?.status === "not_listed" ? "Not separately listed" : "Confirm with organizer",note:field?.summary ?? "A separate application charge could not be confirmed. This does not mean applying is free."};
}
export function hasPublishedApplicationFee(item: FactListing): boolean {
  const field=item.field_facts?.application_fee;
  return item.application_fee != null || publishedPriceOptions(item,"application").length>0 ||
    (field?.status === "confirmed" && typeof field.amount === "number" && Number.isFinite(field.amount) && field.amount >= 0);
}
/** A budget match means at least one published day/event option, not every plan. */
export function comparableBoothFee(item: FactListing): number | null {
  const amounts=publishedPriceOptions(item,"booth").filter(option => option.unit === "day" || option.unit === "event").map(option=>option.amount);
  if (!amounts.length && item.booth_fee != null && Number.isFinite(Number(item.booth_fee))) amounts.push(Number(item.booth_fee));
  return amounts.length ? Math.min(...amounts) : null;
}
