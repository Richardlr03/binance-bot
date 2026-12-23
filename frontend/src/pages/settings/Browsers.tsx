import { useSuspenseQuery } from "@tanstack/react-query";
import { browsersQuery, signOutEverywhere } from "../../api/session";
import { describeBrowser } from "../../lib/browsers";
import { formatMoment } from "../../lib/dates";
import { Pane } from "../../shell/Frame";
import { useSignOut } from "../../shell/useSignOut";
import { Button } from "../../ui/Button";
import { Failure } from "../../ui/Notice";

export function Browsers() {
  const { data: browsers } = useSuspenseQuery(browsersQuery);
  const leave = useSignOut(signOutEverywhere);
  return (
    <Pane aria-labelledby="browsers" className="grow">
      <h2 id="browsers" className="pb-2 font-semibold">
        Signed-in browsers
      </h2>
      <ul>
        {browsers.map((browser) => (
          <li key={browser.id} className="border-t border-rule py-2">
            <p>
              {describeBrowser(browser.user_agent)}
              {browser.current ? <span className="text-muted">, this one</span> : null}
            </p>
            <p className="text-small text-muted">
              Last used {formatMoment(browser.last_seen_at)}
              {browser.ip_address ? ` from ${browser.ip_address}` : ""}
            </p>
          </li>
        ))}
      </ul>
      <div className="grid justify-items-start gap-2 pt-2">
        <Button look="plain" onClick={() => leave.mutate()} disabled={leave.isPending}>
          Sign out everywhere
        </Button>
        <Failure error={leave.error} />
      </div>
    </Pane>
  );
}
