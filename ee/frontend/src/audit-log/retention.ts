/** Retention choices. Bounds mirror `AuditLogSettingsUpdate.retention_days`. */

export const MIN_RETENTION_DAYS = 90;
export const MAX_RETENTION_DAYS = 3650;
const DAYS_PER_YEAR = 365;

export const RETENTION_PRESETS = [
  { days: 90, label: '90 days' },
  // 183, not 180: the EU AI Act warning applies below 183 days.
  { days: 183, label: '6 months' },
  { days: 365, label: '1 year' },
  { days: 1095, label: '3 years' },
] as const;

/** "1 year", "6 months", "90 days", "400 days"; "Forever" for null. */
export function retentionLabel(days: number | null): string {
  if (days === null) return 'Forever';
  const preset = RETENTION_PRESETS.find(p => p.days === days);
  if (preset) return preset.label;
  if (days % DAYS_PER_YEAR === 0) {
    const years = days / DAYS_PER_YEAR;
    return years === 1 ? '1 year' : `${years} years`;
  }
  return days === 1 ? '1 day' : `${days} days`;
}

export function isPresetRetention(days: number): boolean {
  return RETENTION_PRESETS.some(preset => preset.days === days);
}

/** A whole number of days in the API's range, or null. */
export function parseRetentionDays(value: string): number | null {
  if (!/^\d+$/.test(value.trim())) return null;
  const days = Number(value);
  return days >= MIN_RETENTION_DAYS && days <= MAX_RETENTION_DAYS ? days : null;
}
