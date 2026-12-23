import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api, type Task } from "./api";

export const isActive = (task: Task) => task.status === "queued" || task.status === "running";

export function useTasks() {
  return useQuery({
    queryKey: ["tasks"],
    queryFn: () => api.get<Task[]>("/tasks"),
    refetchInterval: (query) => (query.state.data?.some(isActive) ? 1000 : 15000),
  });
}

/** Reload scan results whenever a task has finished since the last look. */
export function useRefreshAfterTasks(tasks: Task[] | undefined) {
  const queryClient = useQueryClient();
  const seen = useRef<string | null>(null);
  const finished = tasks
    ?.filter((task) => !isActive(task))
    .map((task) => task.id)
    .join();
  useEffect(() => {
    if (finished === undefined) return;
    if (seen.current !== null && seen.current !== finished) {
      queryClient.invalidateQueries({ queryKey: ["units"] });
      queryClient.invalidateQueries({ queryKey: ["games"] });
      queryClient.invalidateQueries({ queryKey: ["root-folders"] });
      queryClient.invalidateQueries({ queryKey: ["files"] });
      queryClient.invalidateQueries({ queryKey: ["system"] });
      queryClient.invalidateQueries({ queryKey: ["inbox"] });
      queryClient.invalidateQueries({ queryKey: ["verify"] });
    }
    seen.current = finished;
  }, [finished, queryClient]);
}
