import { useMutation, useQueryClient } from "@tanstack/react-query";

/** Something that you change. After it worked, everything that is on the screen is asked again. */
export function useChange<Input = void, Output = void>(
  change: (input: Input) => Promise<Output>,
  onDone?: (output: Output) => unknown,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: change,
    onSuccess: async (output) => {
      await queryClient.invalidateQueries();
      await onDone?.(output);
    },
  });
}
