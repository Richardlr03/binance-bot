import { type Strategy, type StrategyPair, switchPair, switchStrategy } from "../../api/strategies";
import { useChange } from "../../api/useChange";
import { Failure } from "../../ui/Notice";
import { Switch } from "../../ui/Switch";

/** Whether a strategy trades. What it holds keeps its stop-losses when it is switched off. */
export function OnOff({ strategy: { id, name, status } }: { strategy: Strategy }) {
  const change = useChange((enabled: boolean) => switchStrategy(id, enabled));
  return (
    <div className="grid justify-items-end gap-1">
      <Switch
        label={`${name} trades`}
        isOn={status === "active"}
        isDisabled={change.isPending}
        onChange={(isOn) => change.mutate(isOn)}
      />
      <Failure error={change.error} />
    </div>
  );
}

export function PairSwitch({ strategy, pair }: { strategy: Strategy; pair: StrategyPair }) {
  const change = useChange((enabled: boolean) => switchPair(strategy.id, pair.symbol, enabled));
  return (
    <div className="grid justify-items-end gap-1">
      <Switch
        label={`${strategy.name} trades ${pair.symbol}`}
        isOn={pair.enabled}
        isDisabled={change.isPending}
        onChange={(isOn) => change.mutate(isOn)}
      />
      <Failure error={change.error} />
    </div>
  );
}
