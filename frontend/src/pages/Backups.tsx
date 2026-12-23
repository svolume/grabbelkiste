import { ActionIcon, Button, Group, Menu, Stack, Table, Text, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ellipsis } from "lucide-react";
import { useState } from "react";
import { api, type Backup } from "../api";
import { ConfirmModal, ErrorAlert, ListTable, Note, QueryView } from "../components";
import { useI18n } from "../i18n";
import { isActive, useTasks } from "../tasks";

const url = (name: string) => `/system/backups/${encodeURIComponent(name)}`;

export function Backups() {
  const { t, formatDate, formatBytes } = useI18n();
  const queryClient = useQueryClient();
  const busy = useTasks().data?.some(isActive);
  const [chosen, setChosen] = useState<{ action: "restore" | "delete"; name: string } | null>(null);
  const backups = useQuery({
    queryKey: ["backups"],
    queryFn: () => api.get<Backup[]>("/system/backups"),
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["backups"] });
  const create = useMutation({
    mutationFn: () => api.post("/system/backups"),
    onSuccess: refresh,
  });
  const change = useMutation({
    mutationFn: ({ action, name }: { action: "restore" | "delete"; name: string }) =>
      action === "restore" ? api.post(`${url(name)}/restore`) : api.delete(url(name)),
    onSuccess: (_, { action }) => {
      setChosen(null);
      // After going back everything may be different.
      return action === "restore" ? queryClient.invalidateQueries() : refresh();
    },
  });

  return (
    <Stack gap={8} align="flex-start">
      <Title order={3} size="h4">
        {t("backups")}
      </Title>
      <Text size="sm" maw="64ch">
        {t("backupsHint")}
      </Text>
      <ErrorAlert error={create.error} />
      <Button
        size="xs"
        variant="default"
        loading={create.isPending}
        onClick={() => create.mutate()}
      >
        {t("createBackup")}
      </Button>
      <QueryView query={backups}>
        {(all) =>
          all.length > 0 && (
            <Stack w="100%" maw={720} mt={8}>
              <ListTable minWidth={480}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>{t("created")}</Table.Th>
                    <Table.Th>{t("occasion")}</Table.Th>
                    <Table.Th>{t("size")}</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {all.map((backup) => (
                    <Table.Tr key={backup.name}>
                      <Table.Td className="tabular">{formatDate(backup.created_at)}</Table.Td>
                      <Table.Td>
                        {backup.kind ? (
                          <Note>{t(`backup_${backup.kind}`)}</Note>
                        ) : (
                          <span className="path">{backup.name}</span>
                        )}
                      </Table.Td>
                      <Table.Td className="tabular" data-label={t("size")}>
                        {formatBytes(backup.size)}
                      </Table.Td>
                      <Table.Td className="list-actions">
                        <Group gap={4} justify="flex-end" wrap="nowrap">
                          <Button
                            component="a"
                            href={`/api/v1${url(backup.name)}`}
                            download
                            size="compact-sm"
                            variant="subtle"
                            color="gray"
                          >
                            {t("download")}
                          </Button>
                          <Menu position="bottom-end" shadow="sm">
                            <Menu.Target>
                              <ActionIcon
                                variant="subtle"
                                color="gray"
                                aria-label={`${t("moreActions")}: ${backup.name}`}
                              >
                                <Ellipsis size={16} strokeWidth={1.5} aria-hidden />
                              </ActionIcon>
                            </Menu.Target>
                            <Menu.Dropdown>
                              {(["restore", "delete"] as const).map((action) => (
                                <Menu.Item
                                  key={action}
                                  disabled={action === "restore" && busy}
                                  onClick={() => {
                                    change.reset();
                                    setChosen({ action, name: backup.name });
                                  }}
                                >
                                  {t(action === "restore" ? "restoreBackup" : "remove")}
                                </Menu.Item>
                              ))}
                            </Menu.Dropdown>
                          </Menu>
                        </Group>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </ListTable>
            </Stack>
          )
        }
      </QueryView>
      {chosen && (
        <ConfirmModal
          title={t(chosen.action === "restore" ? "restoreBackup" : "removeBackup")}
          text={t(chosen.action === "restore" ? "confirmRestore" : "confirmRemoveBackup")}
          confirm={chosen.action === "restore" ? t("restoreBackup") : undefined}
          error={change.error}
          loading={change.isPending}
          onConfirm={() => change.mutate(chosen)}
          onClose={() => setChosen(null)}
        />
      )}
    </Stack>
  );
}
