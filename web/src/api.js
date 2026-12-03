export async function api(path, { method = "GET", body, signal } = {}) {
  const response = await fetch("/api/" + path, {
    method,
    signal,
    cache: "no-store",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(
      error.error || "The server could not complete this request.",
    );
  }
  return response.json();
}

export const dateLabel = (date, options) =>
  new Intl.DateTimeFormat(undefined, options).format(new Date(date));
