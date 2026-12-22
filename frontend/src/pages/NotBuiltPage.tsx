import { Page, Pane } from "../shell/Frame";

export function NotBuiltPage({ title }: { title: string }) {
  return (
    <Page title={title}>
      <Pane className="grow">
        <p className="text-muted">This page is not built yet.</p>
      </Pane>
    </Page>
  );
}
