export async function request<T>(url: string, signal?: AbortSignal, method = 'GET'): Promise<T> {
  const response = await fetch(url, { signal, method, headers: { Accept: 'application/json' } });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === 'string' ? error.detail : `Request failed (${response.status}).`);
  }
  return response.json() as Promise<T>;
}

export const percentage = (value: number) => `${(value * 100).toFixed(1)}%`;
export function dateTime(value: string | null | undefined) {
  if (!value) return 'Not available yet';
  return new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(new Date(value));
}
export function day(value: string | null | undefined) {
  if (!value) return 'Not available yet';
  return new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(value));
}
