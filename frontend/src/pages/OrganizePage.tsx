import {
  Alert, Anchor, Box, Button, Checkbox, Code, Group, Modal, Pagination, Paper, Radio, SegmentedControl, Stack,
  Table, Text, TextInput, Title,
} from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import {
  api, type FileMove, type MovePage, type Naming, type NamingGroup, type Operation,
  type RootFolder, type Template,
} from "../api";
import {
  ConfirmModal, ErrorAlert, ListTable, Note, PageHeader, QueryView, SearchInput,
} from "../components";
import { useI18n } from "../i18n";
import { isActive, useTasks } from "../tasks";

const PAGE_SIZE = 50;
const GROUPS: NamingGroup[] = ["pc", "console", "disc", "retro"];

export function useFileTask() {
  const tasks = useTasks();
  const kinds = ["plan", "files", "empty_trash", "duplicates", "verify"];
  return tasks.data?.find((task) => kinds.includes(task.kind) && isActive(task));
}

/** Whether sorted-in files stay in an inbox as well, which confirmations have to say. */
function useKeepsOriginals() {
  const folders = useQuery({
    queryKey: ["root-folders"],
    queryFn: () => api.get<RootFolder[]>("/root-folders"),
  });
  return folders.data?.some((folder) => folder.inbox && folder.inbox_mode !== "move") ?? false;
}

/** Folders that are mounted read-only, so nothing can be moved in them. */
export function ReadOnlyNotice() {
  const { t } = useI18n();
  const folders = useQuery({
    queryKey: ["root-folders"],
    queryFn: () => api.get<RootFolder[]>("/root-folders"),
  });
  const locked = folders.data?.filter((folder) => folder.accessible && !folder.writable) ?? [];
  if (locked.length === 0) return null;
  return (
    <Alert color="gray" title={t("readOnlyTitle")}>
      {t("readOnlyText", { folders: locked.map((folder) => folder.path).join(", ") })}
    </Alert>
  );
}

export function OrganizePage() {
  const { t, formatNumber } = useI18n();
  const queryClient = useQueryClient();
  const task = useFileTask();
  const plan = useMutation({
    mutationFn: () => api.post("/organize/plan"),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
  return (
    <Stack gap={24}>
      <PageHeader title={t("organize")}>
        <Button disabled={!!task || plan.isPending} onClick={() => plan.mutate()}>
          {t("makePlan")}
        </Button>
      </PageHeader>
      <ErrorAlert error={plan.error} />
      <ReadOnlyNotice />
      <NamingHint />
      {task ? (
        <Text role="status" className="tabular">
          {t(task.phase ? `phase_${task.phase}` : "status_queued", {
            count: formatNumber(task.progress),
          })}
        </Text>
      ) : (
        <DraftView />
      )}
      <History busy={!!task} />
    </Stack>
  );
}

// --- templates ---

/** Where the files go is set on the settings page. */
function NamingHint() {
  const { t } = useI18n();
  const [before, after] = t("namingHint", { link: "\n" }).split("\n");
  return (
    <Text size="sm" c="dimmed">
      {before}
      <Anchor component={Link} to="/settings/naming" size="sm" underline="always">
        {t("settings_naming")}
      </Anchor>
      {after}
    </Text>
  );
}

type Order = keyof Naming["orders"];
const ORDERS: Order[] = ["game", "platform"];

/** The ready-made order in use, or undefined if folder templates were changed by hand. */
function currentOrder({ orders, templates }: Naming) {
  return ORDERS.find((order) =>
    GROUPS.every((group) => templates[group].folder === orders[order][group]),
  );
}

export function NamingSettings() {
  const { t } = useI18n();
  return (
    <Stack gap={24}>
      <PageHeader title={t("settings_naming")} />
      <Text maw="64ch">{t("namingIntro")}</Text>
      <Templates />
    </Stack>
  );
}

function Templates() {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const naming = useQuery({
    queryKey: ["naming"],
    queryFn: () => api.get<Naming>("/settings/naming"),
  });
  const [editing, setEditing] = useState<NamingGroup | null>(null);
  const sort = useMutation({
    mutationFn: (order: Order) => {
      const { orders, templates } = naming.data!;
      const body = GROUPS.map((group) => [
        group,
        { folder: orders[order][group], file: templates[group].file },
      ]);
      return api.put<Naming>("/settings/naming", Object.fromEntries(body));
    },
    onSuccess: (data) => {
      queryClient.setQueryData(["naming"], data);
      return queryClient.invalidateQueries({ queryKey: ["files"] });
    },
  });
  return (
    <Stack gap={12}>
      <Title order={3} size="h4">
        {t("sortOrder")}
      </Title>
      <QueryView query={naming}>
        {(data) => (
          <>
            <Radio.Group
              aria-label={t("sortOrder")}
              value={currentOrder(data) ?? ""}
              onChange={(value) => sort.mutate(value as Order)}
            >
              <Group gap="12px 32px" align="flex-start">
                {ORDERS.map((order) => (
                  <Radio
                    key={order}
                    value={order}
                    disabled={sort.isPending}
                    label={t(`order_${order}`)}
                    description={t(`orderHint_${order}`)}
                  />
                ))}
              </Group>
            </Radio.Group>
            {!currentOrder(data) && (
              <Text size="sm" c="dimmed">
                {t("orderCustom")}
              </Text>
            )}
            <ErrorAlert error={sort.error} />
            <ListTable minWidth={680}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>{t("appliesTo")}</Table.Th>
                  <Table.Th>{t("example")}</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {GROUPS.map((group) => (
                  <Table.Tr key={group}>
                    <Table.Td>{t(`naming_${group}`)}</Table.Td>
                    <Table.Td className="path">{data.examples[group]}</Table.Td>
                    <Table.Td className="list-actions">
                      <Button
                        size="compact-sm"
                        variant="subtle"
                        color="gray"
                        onClick={() => setEditing(group)}
                      >
                        {t("edit")}
                      </Button>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </ListTable>
            {editing && (
              <TemplateModal group={editing} naming={data} onClose={() => setEditing(null)} />
            )}
          </>
        )}
      </QueryView>
    </Stack>
  );
}

function TemplateModal(props: { group: NamingGroup; naming: Naming; onClose: () => void }) {
  const { t, errorText } = useI18n();
  const { group, naming, onClose } = props;
  const queryClient = useQueryClient();
  const [template, setTemplate] = useState<Template>(naming.templates[group]);
  const [debounced] = useDebouncedValue(template, 250);
  const example = useQuery({
    queryKey: ["naming-example", group, debounced],
    queryFn: () =>
      api.post<{ example: string | null; error: string | null }>("/settings/naming/example", {
        group,
        template: debounced,
      }),
    placeholderData: keepPreviousData,
  });
  const save = useMutation({
    mutationFn: () => api.put<Naming>("/settings/naming", { [group]: template }),
    onSuccess: (data) => {
      queryClient.setQueryData(["naming"], data);
      queryClient.invalidateQueries({ queryKey: ["files"] });
      onClose();
    },
  });
  const set = (changes: Partial<Template>) => setTemplate((old) => ({ ...old, ...changes }));
  return (
    <Modal opened onClose={onClose} size="lg" title={t(`naming_${group}`)}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Stack>
          <TextInput
            label={t("templateFolder")}
            description={t("templateFolderHint")}
            spellCheck={false}
            maxLength={300}
            value={template.folder}
            onChange={(event) => set({ folder: event.currentTarget.value })}
          />
          <TextInput
            label={t("templateFile")}
            description={t("templateFileHint")}
            spellCheck={false}
            required
            maxLength={300}
            value={template.file}
            onChange={(event) => set({ file: event.currentTarget.value })}
          />
          <div aria-live="polite">
            <Text size="sm" c="dimmed">
              {t("example")}
            </Text>
            <Text className={example.data?.example ? "path" : undefined} size="sm">
              {example.data?.example ??
                (example.data?.error ? errorText(example.data.error) : "\u00a0")}
            </Text>
          </div>
          <div>
            <Text size="sm" c="dimmed" mb={4}>
              {t("fields")}
            </Text>
            <dl className="fields">
              {naming.fields.map((name) => (
                <div key={name}>
                  <dt>
                    <Code>{`{${name}}`}</Code>
                  </dt>
                  <dd>{t(`field_${name}`)}</dd>
                </div>
              ))}
            </dl>
          </div>
          <ErrorAlert error={save.error} />
          <Group justify="space-between">
            <Button
              variant="subtle"
              color="gray"
              onClick={() => setTemplate(naming.defaults[group])}
            >
              {t("useDefault")}
            </Button>
            <Group gap={8}>
              <Button variant="default" onClick={onClose}>
                {t("cancel")}
              </Button>
              <Button type="submit" loading={save.isPending}>
                {t("save")}
              </Button>
            </Group>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

// --- preview ---

function DraftView() {
  const { t, formatNumber, formatDate } = useI18n();
  const queryClient = useQueryClient();
  const [state, setState] = useState<"planned" | "blocked">("planned");
  const [search, setSearch] = useState("");
  const [debouncedSearch] = useDebouncedValue(search.trim(), 250);
  const [page, setPage] = useState(1);
  const [without, setWithout] = useState<Set<number>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const keepsOriginals = useKeepsOriginals();
  const params = new URLSearchParams({
    state,
    search: debouncedSearch,
    limit: String(PAGE_SIZE),
    offset: String((page - 1) * PAGE_SIZE),
  }).toString();
  const draft = useQuery({
    queryKey: ["files", "draft", params],
    queryFn: () => api.get<MovePage>(`/organize/draft?${params}`),
    placeholderData: keepPreviousData,
  });
  const operation = draft.data?.operation;
  // A new plan has other entries, so what was left out of the old one means nothing.
  useEffect(() => {
    setWithout(new Set());
    setPage(1);
  }, [operation?.id]);
  const apply = useMutation({
    mutationFn: (id: number) =>
      api.post(`/organize/${id}/apply`, { without: [...without] }),
    onSuccess: () => {
      setConfirming(false);
      queryClient.invalidateQueries({ queryKey: ["files"] });
      return queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });
  if (!operation)
    return draft.isPending ? null : (
      <Stack gap={8}>
        <ErrorAlert error={draft.error} />
        <Title order={3} size="h4">
          {t("preview")}
        </Title>
        <Text c="dimmed" maw="64ch">
          {t("noPlan")}
        </Text>
      </Stack>
    );

  const planned = operation.counts.planned ?? 0;
  const blocked = operation.counts.blocked ?? 0;
  const count = planned - without.size;
  const items = draft.data?.items ?? [];
  const pages = Math.max(1, Math.ceil((draft.data?.total ?? 0) / PAGE_SIZE));
  const toggle = (moves: FileMove[], on: boolean) =>
    setWithout((old) => {
      const next = new Set(old);
      for (const move of moves) {
        if (on) next.delete(move.id);
        else next.add(move.id);
      }
      return next;
    });
  const chosen = (move: FileMove) => !without.has(move.id);

  return (
    <Stack>
      <Group justify="space-between" gap="8px 16px">
        <Group gap="0 12px" align="baseline">
          <Title order={3} size="h4">
            {t("preview")}
          </Title>
          <Text size="sm" c="dimmed">
            {formatDate(operation.created_at)}
          </Text>
        </Group>
        {planned > 0 && (
          <Button disabled={count === 0} onClick={() => setConfirming(true)}>
            {t("applyPlan", { count: formatNumber(count) })}
          </Button>
        )}
      </Group>
      {planned + blocked === 0 ? (
        <Text c="dimmed">{t("nothingToMove")}</Text>
      ) : (
        <>
          <div className="toolbar">
            <SegmentedControl
              aria-label={t("status")}
              value={state}
              onChange={(value) => {
                setState(value as typeof state);
                setPage(1);
              }}
              data={[
                { value: "planned", label: t("planPlanned", { count: formatNumber(planned) }) },
                { value: "blocked", label: t("planBlocked", { count: formatNumber(blocked) }) },
              ]}
            />
            <SearchInput
              value={search}
              onChange={(value) => {
                setSearch(value);
                setPage(1);
              }}
            />
          </div>
          {items.length === 0 ? (
            <Text c="dimmed">{t(debouncedSearch ? "noResults" : "nothingToMove")}</Text>
          ) : (
            <ListTable minWidth={640} selectable={state === "planned"}>
              {state === "planned" && (
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th w={40}>
                      <Checkbox
                        aria-label={t("selectPage")}
                        checked={items.every(chosen)}
                        indeterminate={items.some(chosen) && !items.every(chosen)}
                        label={
                          <Box component="span" hiddenFrom="sm">
                            {t("selectPage")}
                          </Box>
                        }
                        onChange={(event) => toggle(items, event.currentTarget.checked)}
                      />
                    </Table.Th>
                    <Table.Th>{t("fromTo")}</Table.Th>
                  </Table.Tr>
                </Table.Thead>
              )}
              <Table.Tbody>
                {items.map((move) => (
                  <Table.Tr key={move.id}>
                    {state === "planned" && (
                      <Table.Td className="list-select">
                        <Checkbox
                          aria-label={t("selectRow", { name: move.files[0][0] })}
                          checked={chosen(move)}
                          onChange={(event) => toggle([move], event.currentTarget.checked)}
                        />
                      </Table.Td>
                    )}
                    <Table.Td>
                      <MoveText move={move} />
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </ListTable>
          )}
          {pages > 1 && <Pagination total={pages} value={page} onChange={setPage} />}
        </>
      )}
      {confirming && (
        <ConfirmModal
          title={t("organize")}
          text={[
            t("confirmApply", { count: formatNumber(count) }),
            keepsOriginals && t("confirmApplyKept"),
          ].filter(Boolean).join(" ")}
          confirm={t("applyPlan", { count: formatNumber(count) })}
          harmless
          error={apply.error}
          loading={apply.isPending}
          onConfirm={() => apply.mutate(operation.id)}
          onClose={() => {
            apply.reset();
            setConfirming(false);
          }}
        />
      )}
    </Stack>
  );
}

/** Old and new path, with the part that changes set off from the part that stays. */
function MoveText({ move }: { move: FileMove }) {
  const { t, formatNumber } = useI18n();
  const [old, next] = move.files[0];
  const more = move.files.length - 1;
  return (
    <>
      <Group gap="0 12px">
        <Text size="sm" lh="20px" fw={500}>
          {move.title}
        </Text>
        {move.mode !== "move" && <Note>{t(`mode_${move.mode}`)}</Note>}
        {more > 0 && <Note>{t("moreFiles", { count: formatNumber(more) })}</Note>}
        {move.companions.length > 0 && (
          <Note title={move.companions.map(([from]) => from).join("\n")}>
            {t("companions", { count: formatNumber(move.companions.length) })}
          </Note>
        )}
        {move.problem && (
          <Note mark={move.state === "failed" ? "failed" : "incomplete"}>
            {t(`problem_${move.problem}`)}
          </Note>
        )}
        {move.state === "undone" && <Note>{t("moveUndone")}</Note>}
        {move.state === "skipped" && <Note>{t("moveSkipped")}</Note>}
      </Group>
      <div className="move">
        <span>{t("from")}</span>
        <Changed text={old} other={next} mark={move.mode === "move" ? "move-old" : undefined} />
        <span>{t("to")}</span>
        <Changed text={next} other={old} mark="move-new" />
      </div>
    </>
  );
}

function Changed({ text, other, mark }: { text: string; other: string; mark?: string }) {
  const parts = text.split("/");
  const others = other.split("/");
  let start = 0;
  while (start < parts.length - 1 && parts[start] === others[start]) start++;
  let end = 0;
  while (
    end < parts.length - start &&
    end < others.length - start &&
    parts[parts.length - 1 - end] === others[others.length - 1 - end]
  )
    end++;
  const join = (from: number, to: number) =>
    parts.slice(from, to).map((part, i) => part + (from + i < parts.length - 1 ? "/" : "")).join("");
  return (
    <span className="path">
      {join(0, start)}
      <span className={mark}>{join(start, parts.length - end)}</span>
      {join(parts.length - end, parts.length)}
    </span>
  );
}

// --- what was done ---

function History({ busy }: { busy: boolean }) {
  const { t, formatDate, formatNumber } = useI18n();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState<Operation | null>(null);
  const [undoing, setUndoing] = useState<Operation | null>(null);
  const keepsOriginals = useKeepsOriginals();
  const operations = useQuery({
    queryKey: ["files", "operations"],
    queryFn: () => api.get<Operation[]>("/operations"),
  });
  const undo = useMutation({
    mutationFn: (id: number) => api.post(`/operations/${id}/undo`),
    onSuccess: () => {
      setUndoing(null);
      queryClient.invalidateQueries({ queryKey: ["files"] });
      return queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });
  if (!operations.data?.length) return <ErrorAlert error={operations.error} />;
  return (
    <Stack gap={8}>
      <Title order={3} size="h4">
        {t("history")}
      </Title>
      <ListTable minWidth={640}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>{t("action")}</Table.Th>
            <Table.Th>{t("result")}</Table.Th>
            <Table.Th>{t("started")}</Table.Th>
            <Table.Th />
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {operations.data.map((operation) => {
            const { counts } = operation;
            const done = (counts.done ?? 0) + (counts.undone ?? 0) + (counts.purged ?? 0);
            const failed = (counts.failed ?? 0) + (counts.blocked ?? 0);
            return (
              <Table.Tr key={operation.id}>
                <Table.Td>{t(`operation_${operation.kind}`)}</Table.Td>
                <Table.Td>
                  <Group gap="0 12px">
                    <Text size="sm" className="tabular">
                      {t("entriesDone", { count: formatNumber(done) })}
                    </Text>
                    {failed > 0 && (
                      <Note mark="failed">
                        {t("entriesFailed", { count: formatNumber(failed) })}
                      </Note>
                    )}
                    {operation.kind === "organize" && !!counts.undone && (
                      <Note>{t("entriesUndone", { count: formatNumber(counts.undone) })}</Note>
                    )}
                  </Group>
                </Table.Td>
                <Table.Td className="tabular nowrap">{formatDate(operation.created_at)}</Table.Td>
                <Table.Td className="list-actions">
                  <Group gap={4} justify="flex-end" wrap="nowrap">
                    <Button
                      size="compact-sm"
                      variant="subtle"
                      color="gray"
                      onClick={() => setOpen(operation)}
                    >
                      {t("details")}
                    </Button>
                    {operation.kind === "organize" && !!counts.done && (
                      <Button
                        size="compact-sm"
                        variant="subtle"
                        color="gray"
                        disabled={busy}
                        onClick={() => setUndoing(operation)}
                      >
                        {t("undo")}
                      </Button>
                    )}
                  </Group>
                </Table.Td>
              </Table.Tr>
            );
          })}
        </Table.Tbody>
      </ListTable>
      {open && <OperationModal operation={open} onClose={() => setOpen(null)} />}
      {undoing && (
        <ConfirmModal
          title={t("undo")}
          text={[
            t("confirmUndo", { count: formatNumber(undoing.counts.done ?? 0) }),
            keepsOriginals && t("confirmUndoKept"),
          ].filter(Boolean).join(" ")}
          confirm={t("undo")}
          harmless
          error={undo.error}
          loading={undo.isPending}
          onConfirm={() => undo.mutate(undoing.id)}
          onClose={() => {
            undo.reset();
            setUndoing(null);
          }}
        />
      )}
    </Stack>
  );
}

function OperationModal({ operation, onClose }: { operation: Operation; onClose: () => void }) {
  const { t } = useI18n();
  const [page, setPage] = useState(1);
  const moves = useQuery({
    queryKey: ["files", "operation", operation.id, page],
    queryFn: () =>
      api.get<MovePage>(
        `/operations/${operation.id}/moves?limit=${PAGE_SIZE}&offset=${(page - 1) * PAGE_SIZE}`,
      ),
    placeholderData: keepPreviousData,
  });
  return (
    <Modal opened onClose={onClose} size="xl" title={t(`operation_${operation.kind}`)}>
      <QueryView query={moves}>
        {({ items, total }) => (
          <Stack>
            {items.map((move) => (
              <Paper key={move.id} withBorder p="sm">
                <MoveText move={move} />
              </Paper>
            ))}
            {total > PAGE_SIZE && (
              <Pagination
                total={Math.ceil(total / PAGE_SIZE)}
                value={page}
                onChange={setPage}
              />
            )}
          </Stack>
        )}
      </QueryView>
    </Modal>
  );
}
