import { Button, Group, Pagination, Paper, Stack, Table, Text } from "@mantine/core";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, type TrashPage as Trash, type UnitFilter, type UnitPage } from "../api";
import { ConfirmModal, ErrorAlert, ListTable, PageHeader, QueryView } from "../components";
import { useI18n } from "../i18n";
import { ReadOnlyNotice, useFileTask } from "./OrganizePage";

const PAGE_SIZE = 50;
const OUTDATED: UnitFilter = {
  state: "imported",
  search: "",
  platform: null,
  needs_review: false,
  outdated: true,
  inbox: false,
};

/** Move, restore or delete, then show what became of it. */
export function useTrashAction(onSuccess?: () => void) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ path, body }: { path: string; body: unknown }) => api.post(path, body),
    onSuccess: () => {
      onSuccess?.();
      queryClient.invalidateQueries({ queryKey: ["files"] });
      return queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });
}

export function TrashPage() {
  const { t, formatBytes, formatDate, formatNumber } = useI18n();
  const task = useFileTask();
  const [page, setPage] = useState(1);
  // Ids to delete for good, or "all".
  const [deleting, setDeleting] = useState<number[] | "all" | null>(null);
  const trash = useQuery({
    queryKey: ["files", "trash", page],
    queryFn: () =>
      api.get<Trash>(`/trash?limit=${PAGE_SIZE}&offset=${(page - 1) * PAGE_SIZE}`),
    placeholderData: keepPreviousData,
  });
  const outdated = useQuery({
    queryKey: ["units", "outdated-count"],
    queryFn: () => api.get<UnitPage>("/units?state=imported&outdated=true&limit=1"),
  });
  const act = useTrashAction();
  const remove = useTrashAction(() => setDeleting(null));
  const busy = !!task || act.isPending;
  const pages = Math.max(1, Math.ceil((trash.data?.total ?? 0) / PAGE_SIZE));
  const beyondEnd = !!trash.data && !trash.isPlaceholderData && page > pages;
  useEffect(() => {
    if (beyondEnd) setPage(pages);
  }, [beyondEnd, pages]);

  return (
    <Stack gap={24}>
      <PageHeader
        title={t("trash")}
        count={trash.data?.total ? formatBytes(trash.data.size) : undefined}
      >
        {!!trash.data?.total && (
          <Button color="red" variant="light" disabled={busy} onClick={() => setDeleting("all")}>
            {t("emptyTrash")}
          </Button>
        )}
      </PageHeader>
      <ErrorAlert error={act.error} />
      <ReadOnlyNotice />
      {task && (
        <Text role="status" className="tabular">
          {t(task.phase ? `phase_${task.phase}` : "status_queued", {
            count: formatNumber(task.progress),
          })}
        </Text>
      )}
      {!!outdated.data?.total && (
        <Paper withBorder p="md">
          <Group justify="space-between">
            <Text size="sm">
              {t("outdatedWaiting", { count: formatNumber(outdated.data.total) })}
            </Text>
            <Button
              size="xs"
              variant="default"
              disabled={busy}
              onClick={() => act.mutate({ path: "/trash", body: { filter: OUTDATED } })}
            >
              {t("toTrash")}
            </Button>
          </Group>
        </Paper>
      )}
      <QueryView query={trash}>
        {({ items, total }) =>
          total === 0 ? (
            <Text c="dimmed" maw="64ch">
              {t("trashEmpty")}
            </Text>
          ) : (
            <>
              <ListTable minWidth={720}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>{t("game")}</Table.Th>
                    <Table.Th className="list-end">{t("size")}</Table.Th>
                    <Table.Th>{t("trashedAt")}</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((item) => (
                    <Table.Tr key={item.id}>
                      <Table.Td>
                        <Text size="sm" lh="20px" fw={500}>
                          {item.title}
                        </Text>
                        <Text className="path" fz={12} c="dimmed">
                          {item.files[0][0]}
                        </Text>
                      </Table.Td>
                      <Table.Td data-label={t("size")} className="list-end tabular nowrap">
                        {formatBytes(item.size)}
                      </Table.Td>
                      <Table.Td data-label={t("trashedAt")} className="tabular nowrap">
                        {item.trashed_at && formatDate(item.trashed_at)}
                      </Table.Td>
                      <Table.Td className="list-actions">
                        <Group gap={4} justify="flex-end" wrap="nowrap">
                          <Button
                            size="compact-sm"
                            variant="subtle"
                            color="gray"
                            disabled={busy}
                            onClick={() =>
                              act.mutate({ path: "/trash/restore", body: { ids: [item.id] } })
                            }
                          >
                            {t("putBack")}
                          </Button>
                          <Button
                            size="compact-sm"
                            variant="subtle"
                            color="red"
                            disabled={busy}
                            onClick={() => setDeleting([item.id])}
                          >
                            {t("deleteForever")}
                          </Button>
                        </Group>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </ListTable>
              {pages > 1 && <Pagination total={pages} value={page} onChange={setPage} />}
            </>
          )
        }
      </QueryView>
      {deleting && trash.data && (
        <ConfirmModal
          title={t(deleting === "all" ? "emptyTrash" : "deleteForever")}
          text={
            deleting === "all"
              ? t("confirmEmptyTrash", {
                  count: formatNumber(trash.data.total),
                  size: formatBytes(trash.data.size),
                })
              : t("confirmDeleteForever", {
                  name: trash.data.items.find((i) => i.id === deleting[0])?.title ?? "",
                })
          }
          confirm={t("deleteForever")}
          error={remove.error}
          loading={remove.isPending}
          onConfirm={() =>
            remove.mutate({
              path: "/trash/empty",
              body: { ids: deleting === "all" ? null : deleting },
            })
          }
          onClose={() => {
            remove.reset();
            setDeleting(null);
          }}
        />
      )}
    </Stack>
  );
}
