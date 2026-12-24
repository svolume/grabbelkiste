import { Button, Checkbox, Group, Modal, Radio, Stack, Text, TextInput } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";
import { api, type Inbox, type InboxMode, type RootFolder } from "../api";
import { ErrorAlert, Note } from "../components";
import { useI18n } from "../i18n";
import { useFileTask } from "./OrganizePage";

const MODES: InboxMode[] = ["move", "link", "copy"];

export function useInboxes() {
  return useQuery({
    queryKey: ["inbox"],
    queryFn: () => api.get<Inbox[]>("/inbox"),
    refetchInterval: 30 * 1000,
  });
}

/** What is going on in the inboxes, above the import list. */
export function InboxStatus() {
  const { t, formatNumber } = useI18n();
  const inboxes = useInboxes().data ?? [];
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const task = useFileTask();
  const sort = useMutation({
    mutationFn: () => api.post("/inbox/sort"),
    onSuccess: () => {
      navigate("/organize"); // the preview appears there
      return queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });
  if (inboxes.length === 0) return null;
  const unsorted = inboxes.reduce((sum, inbox) => sum + inbox.unsorted, 0);
  return (
    <Stack gap={8}>
      {inboxes.map((inbox) => (
        <Group key={inbox.root_folder_id} gap="4px 16px">
          <span className="path">{inbox.path}</span>
          {!inbox.accessible ? (
            <Note mark="failed">{t("notAccessible")}</Note>
          ) : (
            <>
              <Note mark={inbox.pending > 0 ? "wanted" : undefined}>
                {t("inboxPending", { count: formatNumber(inbox.pending) })}
              </Note>
              {inbox.waiting.length > 0 && (
                <Note mark="incomplete" title={inbox.waiting.slice(0, 20).join("\n")}>
                  {t("inboxWaiting", { names: shortList(inbox.waiting) })}
                </Note>
              )}
              {inbox.unsorted > 0 && (
                <Note mark="available">
                  {t("inboxUnsorted", { count: formatNumber(inbox.unsorted) })}
                </Note>
              )}
              {inbox.kept > 0 && (
                <Note title={t("inboxKeptHint")}>
                  {t("inboxKept", { count: formatNumber(inbox.kept) })}
                </Note>
              )}
            </>
          )}
        </Group>
      ))}
      {unsorted > 0 && (
        <Group>
          <Button
            size="xs"
            variant="default"
            disabled={!!task}
            loading={sort.isPending}
            onClick={() => sort.mutate()}
          >
            {t("sortIn")}
          </Button>
        </Group>
      )}
      <ErrorAlert error={sort.error} />
    </Stack>
  );
}

function shortList(names: string[]) {
  return names.length > 2 ? `${names.slice(0, 2).join(", ")} +${names.length - 2}` : names.join(", ");
}

export function InboxModal({ folder, onClose }: { folder: RootFolder; onClose: () => void }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [path, setPath] = useState(folder.inbox ?? t("inboxDefault"));
  const [sort, setSort] = useState(folder.inbox_sort);
  const [mode, setMode] = useState(folder.inbox_mode);
  const save = useMutation({
    mutationFn: (value: string | null) =>
      api.put(`/root-folders/${folder.id}/inbox`, {
        path: value,
        sort: value !== null && sort,
        mode,
      }),
    onSuccess: () => {
      onClose();
      queryClient.invalidateQueries({ queryKey: ["inbox"] });
      queryClient.invalidateQueries({ queryKey: ["files"] }); // the preview may be void now
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["system"] });
      return queryClient.invalidateQueries({ queryKey: ["root-folders"] });
    },
  });
  return (
    <Modal opened onClose={onClose} title={t("inbox")}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate(path);
        }}
      >
        <Stack>
          <Text size="sm">{t("inboxHint")}</Text>
          <TextInput
            label={t("inboxFolder")}
            description={t("inboxFolderHint", { folder: folder.path })}
            data-autofocus
            required
            maxLength={1000}
            value={path}
            onChange={(event) => setPath(event.currentTarget.value)}
          />
          <Checkbox
            label={t("inboxSort")}
            description={t(folder.writable ? "inboxSortHint" : "inboxSortReadOnly")}
            disabled={!folder.writable && !sort}
            checked={sort}
            onChange={(event) => setSort(event.currentTarget.checked)}
          />
          <Radio.Group
            label={t("inboxMode")}
            value={mode}
            onChange={(value) => setMode(value as InboxMode)}
          >
            <Stack gap={12} mt={8}>
              {MODES.map((value) => (
                <Radio
                  key={value}
                  value={value}
                  label={t(`inboxMode_${value}`)}
                  description={t(`inboxModeHint_${value}`)}
                />
              ))}
            </Stack>
          </Radio.Group>
          <ErrorAlert error={save.error} />
          <Group justify="space-between">
            {folder.inbox ? (
              <Button
                variant="subtle"
                color="gray"
                disabled={save.isPending}
                onClick={() => save.mutate(null)}
              >
                {t("inboxOff")}
              </Button>
            ) : (
              <span />
            )}
            <Group gap={8}>
              <Button variant="default" onClick={onClose}>
                {t("cancel")}
              </Button>
              <Button type="submit" loading={save.isPending} disabled={!path.trim()}>
                {t("save")}
              </Button>
            </Group>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
