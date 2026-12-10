export function must<T>(value: T | undefined | null): T {
  if (value === undefined || value === null) {
    throw new Error("Expected a defined value in a test fixture.");
  }
  return value;
}

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
