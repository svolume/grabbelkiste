import {
  Button, Group, Modal, NavLink, ScrollArea, Select, Stack, Table, Text, TextInput,
} from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CornerLeftUp, Folder } from "lucide-react";
import { useState } from "react";
import { api, type DirectoryListing, type RootFolder } from "../api";
import { ConfirmModal, ErrorAlert, ListTable, Note, PageHeader, QueryView } from "../components";
import { useI18n } from "../i18n";
import { isActive, useTasks } from "../tasks";
import { InboxModal } from "./Inbox";
import { usePlatforms } from "./PlatformsPage";

export function RootFoldersPage() {
  const { t, formatBytes, formatDate, formatNumber } = useI18n();
  const tasks = useTasks();
  const queryClient = useQueryClient();
  const platforms = usePlatforms();
  const folders = useQuery({
    queryKey: ["root-folders"],
    queryFn: () => api.get<RootFolder[]>("/root-folders"),
  });
  const [adding, setAdding] = useState(false);
  const [inbox, setInbox] = useState<RootFolder | null>(null);
  const [removing, setRemoving] = useState<RootFolder | null>(null);
  const remove = useMutation({
    mutationFn: (id: number) => api.delete(`/root-folders/${id}`),
    onSuccess: () => {
      setRemoving(null);
      queryClient.invalidateQueries({ queryKey: ["units"] });
      queryClient.invalidateQueries({ queryKey: ["games"] });
      return queryClient.invalidateQueries({ queryKey: ["root-folders"] });
    },
  });
  const scan = useMutation({
    mutationFn: (path: string) => api.post(path),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
  const scanning = (path: string) =>
    tasks.data?.some((task) => isActive(task) && task.subject === path) ?? false;
  const platformName = (id: number | null) =>
    id === null ? t("perSubfolder") : platforms.data?.find((p) => p.id === id)?.name;

  return (
    <Stack gap={24}>
      <PageHeader title={t("rootFolders")}>
          {folders.data && folders.data.length > 1 && (
            <Button variant="default" onClick={() => scan.mutate("/scan")}>
              {t("scanAll")}
            </Button>
          )}
          <Button onClick={() => setAdding(true)}>{t("addRootFolder")}</Button>
      </PageHeader>
      <ErrorAlert error={scan.error} />
      <QueryView query={folders}>
        {(all) =>
          all.length === 0 ? (
            <Text c="dimmed">{t("noRootFolders")}</Text>
          ) : (
            <ListTable minWidth={860}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>{t("path")}</Table.Th>
                  <Table.Th>{t("platform")}</Table.Th>
                  <Table.Th>{t("entries")}</Table.Th>
                  <Table.Th>{t("lastScan")}</Table.Th>
                  <Table.Th>{t("freeSpace")}</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {all.map((folder) => (
                  <Table.Tr key={folder.id}>
                    <Table.Td>
                      <div className="path">{folder.path}</div>
                      {folder.inbox && (
                        <Text size="xs" c="dimmed">
                          {t("inbox")}: {folder.inbox}/
                        </Text>
                      )}
                    </Table.Td>
                    <Table.Td data-label={t("platform")}>{platformName(folder.platform_id)}</Table.Td>
                    <Table.Td data-label={t("entries")} className="tabular">{formatNumber(folder.unit_count)}</Table.Td>
                    <Table.Td data-label={t("lastScan")} className="tabular">
                      {folder.last_scanned_at ? formatDate(folder.last_scanned_at) : t("never")}
                    </Table.Td>
                    <Table.Td className="tabular">
                      {folder.free_bytes !== null && folder.total_bytes !== null ? (
                        t("freeOf", {
                          free: formatBytes(folder.free_bytes),
                          total: formatBytes(folder.total_bytes),
                        })
                      ) : (
                        <Note mark="failed">
                          {t("notAccessible")}
                        </Note>
                      )}
                    </Table.Td>
                    <Table.Td className="list-actions">
                      <Group justify="flex-end" gap={4} wrap="nowrap">
                        <Button
                          size="compact-sm"
                          variant="subtle"
                          color="gray"
                          disabled={!folder.accessible}
                          onClick={() => setInbox(folder)}
                        >
                          {t("inbox")}
                        </Button>
                        <Button
                          size="compact-sm"
                          variant="subtle"
                          color="gray"
                          onClick={() => {
                            remove.reset();
                            setRemoving(folder);
                          }}
                        >
                          {t("remove")}
                        </Button>
                        <Button
                          size="compact-sm"
                          variant="subtle"
                            color="gray"
                          disabled={scanning(folder.path)}
                          onClick={() => scan.mutate(`/root-folders/${folder.id}/scan`)}
                        >
                          {t(scanning(folder.path) ? "scanning" : "scan")}
                        </Button>
                      </Group>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </ListTable>
          )
        }
      </QueryView>
      {inbox && <InboxModal folder={inbox} onClose={() => setInbox(null)} />}
      {adding && <AddModal onClose={() => setAdding(false)} />}
      {removing && (
        <ConfirmModal
          title={removing.path}
          text={t("confirmRemoveFolder")}
          error={remove.error}
          loading={remove.isPending}
          onConfirm={() => remove.mutate(removing.id)}
          onClose={() => setRemoving(null)}
        />
      )}
    </Stack>
  );
}

function AddModal({ onClose }: { onClose: () => void }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const platforms = usePlatforms();
  const [path, setPath] = useState("/");
  const [platformId, setPlatformId] = useState<string | null>(null);
  const add = useMutation({
    mutationFn: () =>
      api.post<RootFolder>("/root-folders", {
        path,
        platform_id: platformId === null ? null : Number(platformId),
      }),
    onSuccess: () => {
      onClose(); // adding a folder also starts its first scan
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      return queryClient.invalidateQueries({ queryKey: ["root-folders"] });
    },
  });
  const goTo = (next: string) => {
    add.reset();
    setPath(next);
  };

  return (
    <Modal opened onClose={onClose} title={t("addRootFolder")} size="lg">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          add.mutate();
        }}
      >
        <Stack>
          <TextInput
            label={t("path")}
            required
            data-autofocus
            value={path}
            onChange={(event) => goTo(event.currentTarget.value)}
          />
          <FolderPicker path={path} onSelect={goTo} />
          <Select
            label={t("platform")}
            description={t("platformHint")}
            placeholder={t("perSubfolder")}
            clearable
            searchable
            data={platforms.data?.map((p) => ({ value: String(p.id), label: p.name })) ?? []}
            value={platformId}
            onChange={setPlatformId}
          />
          <ErrorAlert error={add.error} />
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              {t("cancel")}
            </Button>
            <Button type="submit" loading={add.isPending}>
              {t("useFolder")}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

function FolderPicker({ path, onSelect }: { path: string; onSelect: (path: string) => void }) {
  const { t, errorText } = useI18n();
  const listing = useQuery({
    queryKey: ["filesystem", path],
    queryFn: () => api.get<DirectoryListing>(`/filesystem?path=${encodeURIComponent(path)}`),
  });
  const { data } = listing;

  return (
    <ScrollArea h={220} className="folder-picker">
      {data?.parent && (
        <NavLink
          component="button"
          type="button"
          label=".."
          leftSection={<CornerLeftUp size={16} strokeWidth={1.5} aria-hidden />}
          onClick={() => onSelect(data.parent!)}
        />
      )}
      {data?.directories.map((name) => (
        <NavLink
          key={name}
          component="button"
          type="button"
          label={name}
          leftSection={<Folder size={16} strokeWidth={1.5} aria-hidden />}
          onClick={() => onSelect(`${data.path === "/" ? "" : data.path}/${name}`)}
        />
      ))}
      {data?.directories.length === 0 && (
        <Text c="dimmed" p="sm">
          {t("noSubfolders")}
        </Text>
      )}
      {listing.isError && (
        <Text c="dimmed" p="sm">
          {errorText(listing.error)}
        </Text>
      )}
    </ScrollArea>
  );
}
