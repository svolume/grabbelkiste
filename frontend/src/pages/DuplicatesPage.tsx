import {
  Box, Button, Checkbox, Group, Pagination, Radio, Select, Stack, Text,
} from "@mantine/core";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type DuplicateGroup, type Duplicates, type RootFolder } from "../api";
import { ConfirmModal, ErrorAlert, Note, PageHeader, QueryView } from "../components";
import { useI18n } from "../i18n";
import { ReadOnlyNotice, useFileTask } from "./OrganizePage";
import { usePlatforms } from "./PlatformsPage";
import { useTrashAction } from "./TrashPage";

const PAGE_SIZE = 50;

export function DuplicatesPage() {
  const { t, formatBytes, formatNumber } = useI18n();
  const queryClient = useQueryClient();
  const task = useFileTask();
  const [page, setPage] = useState(1);
  // "3:NES", a root folder and a path in it. Copies in there stay.
  const [prefer, setPrefer] = useState<string | null>(null);
  const [keep, setKeep] = useState<Map<string, number>>(new Map());
  // Groups whose checkbox is not as it is by default.
  const [flipped, setFlipped] = useState<Set<string>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const split = prefer?.indexOf(":") ?? 0;
  const preferred = prefer
    ? { root_folder_id: Number(prefer.slice(0, split)), path: prefer.slice(split + 1) }
    : null;
  const params = new URLSearchParams({
    limit: String(PAGE_SIZE),
    offset: String((page - 1) * PAGE_SIZE),
    ...(preferred && {
      prefer_root: String(preferred.root_folder_id),
      prefer_path: preferred.path,
    }),
  }).toString();
  const list = useQuery({
    queryKey: ["files", "duplicates", params],
    queryFn: () => api.get<Duplicates>(`/duplicates?${params}`),
    placeholderData: keepPreviousData,
  });
  const roots = useQuery({
    queryKey: ["root-folders"],
    queryFn: () => api.get<RootFolder[]>("/root-folders"),
  });
  const search = useMutation({
    mutationFn: () => api.post("/duplicates/search"),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
  const trash = useTrashAction(() => {
    setConfirming(false);
    setKeep(new Map());
    setFlipped(new Set());
    setPage(1);
  });
  // What a click on a checkbox means depends on the group, so remember which ones differ.
  const [differing, setDiffering] = useState<Set<string>>(new Set());
  const toggle = (group: DuplicateGroup) => {
    if (group.differs) setDiffering((old) => new Set(old).add(group.key));
    setFlipped((old) => {
      const next = new Set(old);
      if (!next.delete(group.key)) next.add(group.key);
      return next;
    });
  };
  const without = [...flipped].filter((key) => !differing.has(key));
  const also = [...flipped].filter((key) => differing.has(key));
  const rootName = (id: number) =>
    roots.data && roots.data.length > 1 ? `${roots.data.find((r) => r.id === id)?.path}/` : "";

  return (
    <Stack gap={24}>
      <PageHeader title={t("duplicates")}>
        <Button
          variant={list.data?.total ? "default" : "filled"}
          disabled={!!task || search.isPending}
          onClick={() => search.mutate()}
        >
          {t("searchDuplicates")}
        </Button>
      </PageHeader>
      <ErrorAlert error={search.error ?? (confirming ? null : trash.error)} />
      <ReadOnlyNotice />
      {task && (
        <Text role="status" className="tabular">
          {t(task.phase ? `phase_${task.phase}` : "status_queued", {
            count: formatNumber(task.progress),
          })}
        </Text>
      )}
      <QueryView query={list}>
        {(data) => {
          const groups = data.total - data.differing - without.length + also.length;
          return (
            <>
              {!task && data.open > 0 && (
                <Text c="dimmed" maw="64ch">
                  {t(data.total ? "duplicatesMore" : "duplicatesIntro", {
                    count: formatNumber(data.open),
                  })}
                </Text>
              )}
              {data.total === 0 && data.open === 0 && !task && (
                <Text c="dimmed">{t("noDuplicates")}</Text>
              )}
              {data.total > 0 && (
                <Stack>
                  <Group justify="space-between" align="flex-end">
                    <Select
                      label={t("preferFolder")}
                      description={t("preferFolderHint")}
                      placeholder={t("preferNone")}
                      clearable
                      searchable
                      w={{ base: "100%", sm: 400 }}
                      data={data.folders.map((folder) => ({
                        value: `${folder.root_folder_id}:${folder.path}`,
                        label: `${rootName(folder.root_folder_id)}${folder.path} (${formatNumber(folder.count)})`,
                      }))}
                      value={prefer}
                      onChange={(value) => {
                        setPrefer(value);
                        setKeep(new Map());
                      }}
                    />
                    <Button disabled={!!task || groups === 0} onClick={() => setConfirming(true)}>
                      {t("cleanUp", { count: formatNumber(groups) })}
                    </Button>
                  </Group>
                  <Text size="sm" c="dimmed" className="tabular">
                    {t("duplicatesFound", {
                      count: formatNumber(data.total),
                      size: formatBytes(data.size),
                    })}
                  </Text>
                  <div>
                    {data.items.map((group) => (
                      <GroupRow
                        key={group.key}
                        group={group}
                        rootName={rootName}
                        roots={roots.data}
                        chosen={group.differs === flipped.has(group.key)}
                        keep={keep.get(group.key) ?? group.copies[0].unit_id}
                        onToggle={() => toggle(group)}
                        onKeep={(id) => setKeep((old) => new Map(old).set(group.key, id))}
                      />
                    ))}
                  </div>
                  {data.total > PAGE_SIZE && (
                    <Pagination
                      total={Math.ceil(data.total / PAGE_SIZE)}
                      value={page}
                      onChange={(value) => {
                        setPage(value);
                        window.scrollTo(0, 0);
                      }}
                    />
                  )}
                </Stack>
              )}
              {confirming && (
                <ConfirmModal
                  title={t("duplicates")}
                  text={t("confirmCleanUp", { count: formatNumber(groups) })}
                  confirm={t("toTrash")}
                  harmless
                  error={trash.error}
                  loading={trash.isPending}
                  onConfirm={() =>
                    trash.mutate({
                      path: "/duplicates/trash",
                      body: { prefer: preferred, keep: Object.fromEntries(keep), without, also },
                    })
                  }
                  onClose={() => {
                    trash.reset();
                    setConfirming(false);
                  }}
                />
              )}
            </>
          );
        }}
      </QueryView>
    </Stack>
  );
}

function GroupRow(props: {
  group: DuplicateGroup;
  rootName: (id: number) => string;
  roots: RootFolder[] | undefined;
  chosen: boolean;
  keep: number;
  onToggle: () => void;
  onKeep: (id: number) => void;
}) {
  const { t, formatBytes } = useI18n();
  const platforms = usePlatforms();
  const { group, chosen } = props;
  const first = group.copies[0];
  const severalRoots = (props.roots?.length ?? 0) > 1;
  return (
    <section className="duplicate">
      <Checkbox
        aria-label={t("selectRow", { name: first.game_title })}
        checked={chosen}
        onChange={props.onToggle}
      />
      <Box miw={0}>
        <Group gap="0 12px">
          <Text size="sm" lh="20px" fw={500}>
            {first.game_title}
          </Text>
          <Text size="sm" lh="20px" c="dimmed" className="tabular">
            {formatBytes(group.size)}
          </Text>
          {group.differs && <Note mark="incomplete">{t("duplicateDiffers")}</Note>}
        </Group>
        <Radio.Group
          aria-label={t("keepCopy", { name: first.game_title })}
          value={String(props.keep)}
          onChange={(value) => props.onKeep(Number(value))}
        >
          {group.copies.map((copy) => (
            <Radio
              key={copy.unit_id}
              mt={8}
              size="xs"
              value={String(copy.unit_id)}
              disabled={!chosen}
              label={
                <>
                  <span className="path">
                    {severalRoots && `${copy.root_folder}/`}
                    {copy.path}
                  </span>
                  {group.differs && (
                    <Text span size="xs" c="dimmed">
                      {" "}
                      {[
                        copy.game_title,
                        platforms.data?.find((p) => p.id === copy.platform_id)?.name,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </Text>
                  )}
                  {chosen && copy.unit_id === props.keep && (
                    <Text span size="xs" c="var(--ga-have)">
                      {" "}
                      {t("staysHere")}
                    </Text>
                  )}
                </>
              }
            />
          ))}
        </Radio.Group>
      </Box>
    </section>
  );
}
