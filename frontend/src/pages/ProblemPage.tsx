import { ApiError } from "../api/client";
import { Button } from "../ui/Button";

export function ProblemPage({ error }: { error: unknown }) {
  const reason = error instanceof Error ? error.message : "Something unexpected went wrong.";
  // A server that is away may be back in a moment, so the same page is worth another try.
  const mayPass = error instanceof ApiError && (error.status === 0 || error.status >= 500);
  return (
    <main className="grid min-h-dvh place-items-center bg-ground p-4">
      <div className="grid w-full max-w-sm gap-4 bg-pane p-6 sm:p-8">
        <h1 className="text-title font-semibold">This page did not open</h1>
        <p className="text-muted">{reason}</p>
        {mayPass ? (
          <Button look="main" onClick={() => window.location.reload()}>
            Try again
          </Button>
        ) : (
          <Button look="main" onClick={() => window.location.assign("/")}>
            Go to the Dashboard
          </Button>
        )}
      </div>
    </main>
  );
}
