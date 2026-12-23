import {
  Alert, Box, Button, Checkbox, Group, Pagination, SegmentedControl, Select, Stack, Table, Text,
} from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  api, type ImportResult, type ListedUnit, type Selection, type UnitFilter, type UnitPage,
} from "../api";
import { ErrorAlert, ListTable, Note, PageHeader, QueryView, SearchInput } from "../components";
import { useI18n } from "../i18n";
import { InboxStatus, useInboxes } from "./Inbox";
import { usePlatforms } from "./PlatformsPage";
import { useFileTask } from "./OrganizePage";
import { useTrashAction } from "./TrashPage";
import { DetailModal, EditModal, UnitNotes, useUnitTexts } from "./UnitModals";

const PAGE_SIZE = 50;
const STATES: UnitFilter["state"][] = ["pending", "imported", "ignored"];
type Action = "import" | "import-ready" | "ignore" | "restore" | "unassign";

export function ImportPage() {
  const { t, formatBytes, formatNumber } = useI18n();
  const texts = useUnitTexts();
  const platforms = usePlatforms();
  const queryClient = useQueryClient();

  const [search, setSearch] = useState("");
  const [debouncedSearch] = useDebouncedValue(search.trim(), 250);
  const [state, setState] = useState<UnitFilter["state"]>("pending");
  const [platform, setPlatform] = useState<string | null>(null);
  const [needsReview, setNeedsReview] = useState(false);
  const [outdated, setOutdated] = useState(false);
  const [inInbox, setInInbox] = useState(false);
  const hasInbox = (useInboxes().data?.length ?? 0) > 0;
  const [page, setPage] = useState(1);
  // Single units, kept across pages, or "all" that the filter matches.
  const [selected, setSelected] = useState<Map<number, ListedUnit> | "all">(new Map());
  const [editing, setEditing] = useState<ListedUnit | "selection" | null>(null);
  const [detailId, setDetailId] = useState<number | null>(null);

  const filter: UnitFilter = {
    state,
    search: debouncedSearch,
    platform: platform === null ? null : platform === "none" ? "none" : Number(platform),
    needs_review: state === "pending" && needsReview,
    outdated: state === "imported" && outdated,
    inbox: state !== "ignored" && hasInbox && inInbox,
  };
  const params = new URLSearchParams({
    limit: String(PAGE_SIZE),
    offset: String((page - 1) * PAGE_SIZE),
    state,
    search: debouncedSearch,
    needs_review: String(filter.needs_review),
    outdated: String(filter.outdated),
    inbox: String(filter.inbox),
    ...(platform && { platform }),
  }).toString();
  const units = useQuery({
    queryKey: ["units", params],
    queryFn: () => api.get<UnitPage>(`/units?${params}`),
    placeholderData: keepPreviousData,
  });
  const total = units.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  // The list can shrink below the page being shown.
  if (units.data && !units.isPlaceholderData && page > pages) setPage(pages);

  const clear = () => setSelected(new Map());
  // Selected rows must never be out of sight because of a filter set afterwards.
  const filterBy = (apply: () => void) => {
    apply();
    setPage(1);
    clear();
    act.reset();
  };
  const refresh = () => {
    clear();
    queryClient.invalidateQueries({ queryKey: ["games"] });
    queryClient.invalidateQueries({ queryKey: ["inbox"] });
    queryClient.invalidateQueries({ queryKey: ["tasks"] }); // covers may follow
    return queryClient.invalidateQueries({ queryKey: ["units"] });
  };
  const count = selected === "all" ? total : selected.size;
  const selection: Selection = selected === "all" ? { filter } : { ids: [...selected.keys()] };

  const act = useMutation({
    mutationFn: async (action: Action): Promise<ImportResult | null> => {
      switch (action) {
        case "import":
          return api.post<ImportResult>("/units/import", { selection });
        case "import-ready":
          return api.post<ImportResult>("/units/import", {
            selection: { filter },
            only_ready: true,
          });
        case "ignore":
        case "restore":
          await api.post("/units/ignore", { selection, ignored: action === "ignore" });
          return null;
        case "unassign":
          await api.post("/units/unassign", selection);
          return null;
      }
    },
    onSuccess: refresh,
  });
  const fileTask = useFileTask();
  const trash = useTrashAction(clear);
  const trashButton = (
    <Button
      size="xs"
      variant="default"
      loading={trash.isPending}
      disabled={!!fileTask}
      onClick={() => trash.mutate({ path: "/trash", body: selection })}
    >
      {t("toTrash")}
    </Button>
  );
  const button = (action: Action, label: string, variant = "default") => (
    <Button
      size="xs"
      variant={variant}
      loading={act.isPending && act.variables === action}
      disabled={act.isPending}
      onClick={() => act.mutate(action)}
    >
      {label}
    </Button>
  );

  const toggle = (rows: ListedUnit[], on: boolean) =>
    setSelected((old) => {
      const next = new Map(old === "all" ? units.data?.items.map((u) => [u.id, u]) : old);
      for (const unit of rows) {
        if (on) next.set(unit.id, unit);
        else next.delete(unit.id);
      }
      return next;
    });
  const isSelected = (unit: ListedUnit) => selected === "all" || selected.has(unit.id);

  return (
    <Stack gap={24}>
      <PageHeader title={t("import")} />
      <InboxStatus />
      <div className="toolbar">
        <SegmentedControl
          aria-label={t("status")}
          data={STATES.map((value) => ({ value, label: t(`state_${value}`) }))}
          value={state}
          onChange={(value) => filterBy(() => setState(value as UnitFilter["state"]))}
        />
        <SearchInput value={search} onChange={(value) => filterBy(() => setSearch(value))} />
        <Select
          className="toolbar-select"
          aria-label={t("platform")}
          placeholder={t("allPlatforms")}
          clearable
          searchable
          data={[
            { value: "none", label: t("noPlatform") },
            ...(platforms.data?.map((p) => ({ value: String(p.id), label: p.name })) ?? []),
          ]}
          value={platform}
          onChange={(value) => filterBy(() => setPlatform(value))}
        />
        {state !== "ignored" && hasInbox && (
          <Checkbox
            label={t("onlyInbox")}
            checked={inInbox}
            onChange={(event) => {
              const { checked } = event.currentTarget;
              filterBy(() => setInInbox(checked));
            }}
          />
        )}
        {state === "pending" && (
          <Checkbox
            label={t("onlyReview")}
            checked={needsReview}
            onChange={(event) => {
              const { checked } = event.currentTarget;
              filterBy(() => setNeedsReview(checked));
            }}
          />
        )}
        {state === "imported" && (
          <Checkbox
            label={t("onlyOutdatedFiles")}
            checked={outdated}
            onChange={(event) => {
              const { checked } = event.currentTarget;
              filterBy(() => setOutdated(checked));
            }}
          />
        )}
      </div>

      <ErrorAlert error={act.error ?? trash.error} />
      {act.data && <ImportSummary result={act.data} onClose={act.reset} />}

      <QueryView query={units}>
        {({ ready, items }) =>
          total === 0 ? (
            <Text c="dimmed">
              {t(
                debouncedSearch || platform || filter.inbox || filter.needs_review || filter.outdated
                  ? "foundNoMatch"
                  : `nothing_${state}`,
              )}
            </Text>
          ) : (
            <>
              <Group gap={8} mih={30}>
                {count === 0 ? (
                  <>
                    <Text size="sm" c="dimmed" className="tabular" mr={4}>
                      {t("foundCount", { count: formatNumber(total) })}
                    </Text>
                    {state === "pending" &&
                      ready > 0 &&
                      button(
                        "import-ready",
                        t("importReady", { count: formatNumber(ready) }),
                        "filled",
                      )}
                  </>
                ) : (
                  <>
                    <Text size="sm">{t("selected", { count: formatNumber(count) })}</Text>
                    {state === "pending" && (
                      <>
                        {button("import", t("importSelected"), "filled")}
                        <Button
                          size="xs"
                          variant="default"
                          onClick={() => setEditing("selection")}
                        >
                          {t("edit")}
                        </Button>
                        {button("ignore", t("ignore"))}
                        {trashButton}
                      </>
                    )}
                    {state === "ignored" && button("restore", t("restore"))}
                    {(state === "ignored" || filter.outdated) && trashButton}
                    {state === "imported" && button("unassign", t("unassign"))}
                    {count < total && (
                      <Button
                        size="xs"
                        variant="subtle"
                        color="gray"
                        onClick={() => setSelected("all")}
                      >
                        {t("selectAll", { count: formatNumber(total) })}
                      </Button>
                    )}
                    <Button size="xs" variant="subtle" color="gray" onClick={clear}>
                      {t("clearSelection")}
                    </Button>
                  </>
                )}
              </Group>
              <ListTable minWidth={960} selectable>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th w={40}>
                      <Checkbox
                        aria-label={t("selectPage")}
                        checked={items.every(isSelected)}
                        indeterminate={items.some(isSelected) && !items.every(isSelected)}
                        label={
                          <Box component="span" hiddenFrom="sm">
                            {t("selectPage")}
                          </Box>
                        }
                        onChange={(event) => toggle(items, event.currentTarget.checked)}
                      />
                    </Table.Th>
                    <Table.Th>{t("game")}</Table.Th>
                    <Table.Th>{t("platform")}</Table.Th>
                    <Table.Th>{t("role")}</Table.Th>
                    <Table.Th>{t("version")}</Table.Th>
                    <Table.Th>{t("regionLanguage")}</Table.Th>
                    <Table.Th className="list-end">{t("size")}</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {items.map((unit) => (
                    <Table.Tr key={unit.id}>
                      <Table.Td className="list-select">
                        <Checkbox
                          aria-label={t("selectRow", { name: unit.path })}
                          checked={isSelected(unit)}
                          onChange={(event) => toggle([unit], event.currentTarget.checked)}
                        />
                      </Table.Td>
                      <Table.Td>
                        <Group gap="0 12px">
                          <Text size="sm" lh="20px" fw={500}>
                            {unit.game_title}
                          </Text>
                          {unit.edition && <Note>{unit.edition}</Note>}
                          {state === "pending" && unit.on_wishlist && (
                            <Note mark="wanted">{t("onWishlist")}</Note>
                          )}
                          {state === "pending" && unit.in_library && !unit.on_wishlist && (
                            <Note mark="available" title={t("inLibraryHint")}>
                              {t("inLibrary")}
                            </Note>
                          )}
                          <UnitNotes unit={unit} />
                        </Group>
                        <Text className="path" fz={12} c="dimmed">
                          {unit.path}
                        </Text>
                      </Table.Td>
                      <Table.Td
                        data-label={t("platform")}
                        c={unit.platform_id === null ? "dimmed" : undefined}
                      >
                        {texts.platform(unit)}
                      </Table.Td>
                      <Table.Td data-label={t("role")}>{texts.role(unit)}</Table.Td>
                      <Table.Td data-label={t("version")} className="tabular nowrap">
                        {texts.version(unit)}
                      </Table.Td>
                      <Table.Td data-label={t("regionLanguage")}>
                        {texts.regionLanguage(unit)}
                      </Table.Td>
                      <Table.Td
                        data-label={t("size")}
                        className="list-end tabular nowrap"
                      >
                        {formatBytes(unit.size)}
                      </Table.Td>
                      <Table.Td className="list-actions">
                        <Group gap={4} justify="flex-end" wrap="nowrap">
                          <Button
                            size="compact-sm"
                            variant="subtle"
                            color="gray"
                            onClick={() => setDetailId(unit.id)}
                          >
                            {t("details")}
                          </Button>
                          {state === "pending" && (
                            <Button
                              size="compact-sm"
                              variant="subtle"
                              color="gray"
                              onClick={() => setEditing(unit)}
                            >
                              {t("edit")}
                            </Button>
                          )}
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
      {detailId !== null && <DetailModal id={detailId} onClose={() => setDetailId(null)} />}
      {editing && (
        <EditModal
          selection={editing === "selection" ? selection : { ids: [editing.id] }}
          count={editing === "selection" ? count : 1}
          known={
            editing !== "selection" ? [editing] : selected === "all" ? [] : [...selected.values()]
          }
          onClose={() => setEditing(null)}
          onSaved={(changes) => {
            // Keep the selection: after correcting, importing the same rows comes next.
            setEditing(null);
            if (selected === "all") clear();
            else if (editing === "selection")
              setSelected(new Map([...selected].map(([id, u]) => [id, { ...u, ...changes }])));
            else if (selected.has(editing.id))
              setSelected(new Map(selected).set(editing.id, { ...editing, ...changes }));
            return queryClient.invalidateQueries({ queryKey: ["units"] });
          }}
        />
      )}
    </Stack>
  );
}

function ImportSummary({ result, onClose }: { result: ImportResult; onClose: () => void }) {
  const { t, formatNumber } = useI18n();
  const skipped = Object.entries(result.skipped) as [keyof ImportResult["skipped"], number][];
  return (
    <Alert
      role="status"
      color={skipped.length > 0 ? "orange" : "teal"}
      withCloseButton
      onClose={onClose}
    >
      <Text size="sm">{t("imported", { count: formatNumber(result.imported) })}</Text>
      {result.unsorted > 0 && (
        <Text size="sm">
          {t(result.sorting ? "importedSorting" : "importedUnsorted", {
            count: formatNumber(result.unsorted),
          })}
        </Text>
      )}
      {skipped.map(([reason, count]) => (
        <Text size="sm" key={reason}>
          {t(`skipped_${reason}`, { count: formatNumber(count) })}
        </Text>
      ))}
    </Alert>
  );
}
