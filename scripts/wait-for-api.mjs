// The dashboard starts faster than the API. Waiting here means the first page never shows an error.
const ADDRESS = "http://127.0.0.1:8000/api/health";
const deadline = Date.now() + 60_000;

while (Date.now() < deadline) {
  const answer = await fetch(ADDRESS).catch(() => null);
  if (answer?.ok) process.exit(0);
  await new Promise((resolve) => setTimeout(resolve, 250));
}
console.error("The API did not start within a minute. Its own messages are above.");
process.exit(1);
