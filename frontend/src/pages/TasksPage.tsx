import { Button, Group, Loader, Stack, Table, Text } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type Task } from "../api";
import { ErrorAlert, ListTable, Note, PageHeader, QueryView } from "../components";
import { useI18n } from "../i18n";
import { isActive, useTasks } from "../tasks";

const MARKS = { queued: "wanted", done: "available", failed: "failed", cancelled: undefined } as const;

const TITLES = {
  metadata: "metadataTask",
  plan: "planTask",
  files: "filesTask",
  empty_trash: "emptyTrash",
  duplicates: "searchDuplicates",
  verify: "verify",
} as const;

export function TasksPage() {
  const { t, formatDate } = useI18n();
  const tasks = useTasks();
  const queryClient = useQueryClient();
  const cancel = useMutation({
    mutationFn: (id: number) => api.post(`/tasks/${id}/cancel`),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
  // Finishing just before the click is not an error worth showing.
  const cancelError =
    cancel.error instanceof ApiError && cancel.error.code === "task_not_active"
      ? null
      : cancel.error;

  return (
    <Stack gap={24}>
      <PageHeader title={t("tasks")} />
      <ErrorAlert error={cancelError} />
      <QueryView query={tasks}>
        {(all) =>
          all.length === 0 ? (
            <Text c="dimmed">{t("noTasks")}</Text>
          ) : (
            <ListTable minWidth={760}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>{t("status")}</Table.Th>
                  <Table.Th>{t("folder")}</Table.Th>
                  <Table.Th>{t("result")}</Table.Th>
                  <Table.Th>{t("finished")}</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {all.map((task) => (
                  <Table.Tr key={task.id}>
                    <Table.Td>
                      <TaskStatus status={task.status} />
                    </Table.Td>
                    <Table.Td className={task.subject ? "path" : undefined}>
                        {task.subject || t(TITLES[task.kind as keyof typeof TITLES] ?? "coversTask")}
                      </Table.Td>
                    <Table.Td>
                      <Outcome task={task} />
                    </Table.Td>
                    <Table.Td className="tabular" style={{ whiteSpace: "nowrap" }}>
                      {task.finished_at && formatDate(task.finished_at)}
                    </Table.Td>
                    <Table.Td className="list-actions">
                      {isActive(task) && (
                        <Button
                          size="compact-sm"
                          variant="subtle"
                            color="gray"
                          onClick={() => cancel.mutate(task.id)}
                        >
                          {t("cancel")}
                        </Button>
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </ListTable>
          )
        }
      </QueryView>
    </Stack>
  );
}

function TaskStatus({ status }: { status: Task["status"] }) {
  const { t } = useI18n();
  if (status === "running")
    return (
      <Group gap={8} wrap="nowrap">
        <Loader size={12} aria-hidden />
        <Text size="xs">{t("status_running")}</Text>
      </Group>
    );
  return <Note mark={MARKS[status]}>{t(`status_${status}`)}</Note>;
}

function Outcome({ task }: { task: Task }) {
  const { t, errorText, formatNumber, formatBytes } = useI18n();
  if (task.error) return errorText(new ApiError(0, task.error));
  if (task.phase) return t(`phase_${task.phase}`, { count: formatNumber(task.progress) });
  const { result } = task;
  if (!result) return null;
  const numbers = Object.fromEntries(
    Object.entries(result).map(([key, value]) => [key, formatNumber(value)]),
  );
  if (task.kind === "covers")
    return (
      <>
        <Text size="sm">{t("coversResult", numbers)}</Text>
        {result.failed > 0 && (
          <Text size="sm" c="var(--mantine-color-red-light-color)">
            {t("coversFailed", { count: numbers.failed })}
          </Text>
        )}
      </>
    );
  if (task.kind === "metadata")
    return (
      <>
        {(result.matched > 0 || result.unsure > 0 || result.not_found > 0 || !result.completed) && (
          <Text size="sm">{t("metadataResult", numbers)}</Text>
        )}
        {result.completed > 0 && <Text size="sm">{t("metadataTgdbResult", numbers)}</Text>}
      </>
    );
  if (task.kind === "plan") return <Text size="sm">{t("planResult", numbers)}</Text>;
  if (task.kind === "duplicates")
    return (
      <>
        <Text size="sm">
          {t("duplicatesFound", { count: numbers.groups, size: formatBytes(result.size) })}
        </Text>
        {result.skipped > 0 && (
          <Text size="sm" c="var(--mantine-color-red-light-color)">
            {t("duplicatesSkipped", { count: numbers.skipped })}
          </Text>
        )}
      </>
    );
  if (task.kind === "verify")
    return (
      <>
        <Text size="sm">{t("verifyTaskResult", numbers)}</Text>
        {result.skipped > 0 && (
          <Text size="sm" c="var(--mantine-color-red-light-color)">
            {t("duplicatesSkipped", { count: numbers.skipped })}
          </Text>
        )}
      </>
    );
  if (task.kind === "files" || task.kind === "empty_trash")
    return (
      <>
        <Text size="sm">
          {task.kind === "files"
            ? t("entriesDone", { count: numbers.done })
            : t("trashResult", { count: numbers.deleted, size: formatBytes(result.size) })}
        </Text>
        {result.failed > 0 && (
          <Text size="sm" c="var(--mantine-color-red-light-color)">
            {t("entriesFailed", { count: numbers.failed })}
          </Text>
        )}
      </>
    );
  return (
    <>
      <Text size="sm">{t("scanResult", numbers)}</Text>
      {result.ignored > 0 && (
        <Text size="sm" c="dimmed">
          {t("scanIgnored", { count: numbers.ignored })}
        </Text>
      )}
      {result.skipped > 0 && (
        <Text size="sm" c="var(--mantine-color-red-light-color)">
          {t("scanSkipped", { count: numbers.skipped })}
        </Text>
      )}
      {result.unreadable > 0 && (
        <Text size="sm" c="var(--mantine-color-red-light-color)">
          {t("scanUnreadable", { count: numbers.unreadable })}
        </Text>
      )}
    </>
  );
}
