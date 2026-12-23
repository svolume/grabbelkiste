import {
  Anchor, Box, Button, Center, Checkbox, Group, Pagination, Popover, SegmentedControl, Select, Stack,
  Table, Text, UnstyledButton, VisuallyHidden,
} from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  LayoutGrid, Rows3, SlidersHorizontal, type LucideIcon,
} from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";
import { api, type Facets, type GameListItem, type GamePage, type ReleaseStatus } from "../api";
import { ErrorAlert, ListTable, PageHeader, QueryView, SearchInput } from "../components";
import { useI18n, type Key } from "../i18n";
import { AddToCollectionModal } from "./CollectionsPage";
import { AddGameModal, Cover, PlatformStatuses, STATUSES, StatusLabel } from "./library";
import { usePlatforms } from "./PlatformsPage";

const PAGE_SIZE = 60;
const FILTERS = ["search", "platform", "status", "genre", "region", "language", "collection", "outdated"] as const;
// Behind a button, so that the covers start higher up the page.
const MORE_FILTERS = ["collection", "genre", "region", "language", "outdated"] as const;
const VIEW_KEY = "grabbelkiste-library-view";

export function LibraryPage() {
  const { t, formatNumber } = useI18n();
  const platforms = usePlatforms();
  // Filters live in the address, so going back from a game returns to the same list.
  const [params, setParams] = useSearchParams();
  const [adding, setAdding] = useState(false);
  // Null while not selecting.
  const [selected, setSelected] = useState<Set<number> | "all" | null>(null);
  const [collecting, setCollecting] = useState(false);
  const [view, setView] = useState(
    localStorage.getItem(VIEW_KEY) === "table" ? "table" : "grid",
  );
  const set = (name: string, value: string | null) =>
    setParams(
      (old) => {
        const next = new URLSearchParams(old);
        if (value) next.set(name, value);
        else next.delete(name);
        if (name !== "page") next.delete("page");
        return next;
      },
      { replace: true },
    );

  const [search, setSearch] = useState(params.get("search") ?? "");
  const [debouncedSearch] = useDebouncedValue(search.trim(), 250);
  useEffect(() => {
    if (debouncedSearch !== (params.get("search") ?? "")) set("search", debouncedSearch);
    // Only typing changes the address, not the other way round.
  }, [debouncedSearch]);

  const filter = Object.fromEntries(
    FILTERS.flatMap((name) => {
      const value = params.get(name);
      return value ? [[name, value]] : [];
    }),
  );
  // "All" means all that the filter finds, so it ends when that changes.
  const filterKey = JSON.stringify(filter);
  useEffect(() => setSelected((old) => (old === "all" ? new Set() : old)), [filterKey]);

  const page = Math.max(1, Number(params.get("page")) || 1);
  const sort = params.get("sort") ?? "title";
  const query = new URLSearchParams({
    limit: String(PAGE_SIZE),
    offset: String((page - 1) * PAGE_SIZE),
    sort,
  });
  for (const [name, value] of Object.entries(filter)) query.set(name, value);
  const games = useQuery({
    queryKey: ["games", "list", query.toString()],
    queryFn: () => api.get<GamePage>(`/games?${query}`),
    placeholderData: keepPreviousData,
  });
  const facets = useQuery({
    queryKey: ["games", "facets"],
    queryFn: () => api.get<Facets>("/games/facets"),
  });
  const pages = Math.max(1, Math.ceil((games.data?.total ?? 0) / PAGE_SIZE));
  const beyondEnd = !!games.data && !games.isPlaceholderData && page > pages;
  useEffect(() => {
    if (beyondEnd) set("page", String(pages));
  }, [beyondEnd, pages]);
  const total = games.data?.total ?? 0;
  const count = selected === null ? 0 : selected === "all" ? total : selected.size;
  const selection = selected === "all" ? { filter } : { ids: [...(selected ?? [])] };
  const collection = params.get("collection");
  const queryClient = useQueryClient();
  const take = useMutation({
    mutationFn: () => api.post("/collections/take", { name: collection, ...selection }),
    onSuccess: () => {
      setSelected(null);
      return queryClient.invalidateQueries({ queryKey: ["games"] });
    },
  });
  const pick: Pick | undefined =
    selected === null
      ? undefined
      : {
          has: (id) => selected === "all" || selected.has(id),
          toggle: (id) => {
            const next =
              selected === "all" ? new Set(games.data?.items.map((g) => g.id)) : new Set(selected);
            if (!next.delete(id)) next.add(id);
            setSelected(next);
          },
        };
  const filtered = FILTERS.some((name) => params.get(name));
  const moreFilters = MORE_FILTERS.filter((name) => params.get(name)).length;

  const facet = (name: string, empty: Key, values: string[] | undefined) =>
    values && values.length > 0 ? (
      <Select
        aria-label={t(empty)}
        placeholder={t(empty)}
        clearable
        searchable
        // Inside the popover, or choosing a value would count as a click outside it.
        comboboxProps={{ withinPortal: false }}
        data={values}
        value={params.get(name)}
        onChange={(value) => set(name, value)}
      />
    ) : null;

  return (
    <Stack gap={24}>
      <PageHeader
        title={t("library")}
        count={games.data && t("gameCount", { count: formatNumber(games.data.total) })}
      >
        {total > 0 && (
          <Button
            variant="default"
            onClick={() => {
              take.reset();
              setSelected(selected === null ? new Set() : null);
            }}
          >
            {t(selected === null ? "select" : "doneSelecting")}
          </Button>
        )}
        <Button onClick={() => setAdding(true)}>{t("addGame")}</Button>
      </PageHeader>
      <div className="toolbar">
        <SearchInput value={search} onChange={setSearch} />
        <Select
          className="toolbar-select"
          aria-label={t("platform")}
          placeholder={t("allPlatforms")}
          clearable
          searchable
          data={platforms.data?.map((p) => ({ value: String(p.id), label: p.name })) ?? []}
          value={params.get("platform")}
          onChange={(value) => set("platform", value)}
        />
        <Select
          className="toolbar-select"
          aria-label={t("status")}
          placeholder={t("allStatuses")}
          clearable
          data={STATUSES.map((value) => ({ value, label: t(`rel_${value}`) }))}
          value={params.get("status")}
          onChange={(value) => set("status", value)}
          renderOption={({ option }) => <StatusLabel status={option.value as ReleaseStatus} />}
        />
        <Popover position="bottom-start" width={264} trapFocus shadow="sm">
          <Popover.Target>
            <Button
              variant="default"
              px={12}
              leftSection={<SlidersHorizontal size={16} strokeWidth={1.5} aria-hidden />}
            >
              {t("moreFilters")}
              {moreFilters > 0 && ` (${moreFilters})`}
            </Button>
          </Popover.Target>
          <Popover.Dropdown>
            <Stack gap={12}>
              {facet("collection", "allCollections", facets.data?.collections)}
              {facet("genre", "allGenres", facets.data?.genres)}
              {facet("region", "allRegions", facets.data?.regions)}
              {facet("language", "allLanguages", facets.data?.languages)}
              <Checkbox
                label={t("onlyOutdated")}
                checked={params.get("outdated") === "true"}
                onChange={(event) => set("outdated", event.currentTarget.checked ? "true" : null)}
              />
            </Stack>
          </Popover.Dropdown>
        </Popover>
        <div className="toolbar-end">
          <Select
            className="toolbar-select"
            aria-label={t("sortBy")}
            allowDeselect={false}
            data={(["title", "year", "added"] as const).map((value) => ({
              value,
              label: t(`sort_${value}`),
            }))}
            value={sort}
            onChange={(value) => set("sort", value)}
          />
          <SegmentedControl
            aria-label={t("view")}
            data={[
              { value: "grid", label: viewLabel(LayoutGrid, t("view_grid")) },
              { value: "table", label: viewLabel(Rows3, t("view_table")) },
            ]}
            value={view}
            onChange={(value) => {
              localStorage.setItem(VIEW_KEY, value);
              setView(value);
            }}
          />
        </div>
      </div>
      {selected !== null && (
        <Group gap={8} role="status">
          <Text size="sm" className="tabular" mr={4}>
            {t("selected", { count: formatNumber(count) })}
          </Text>
          <Button size="xs" disabled={count === 0} onClick={() => setCollecting(true)}>
            {t("addToCollection")}
          </Button>
          {collection && (
            <Button
              size="xs"
              variant="default"
              disabled={count === 0}
              loading={take.isPending}
              onClick={() => take.mutate()}
            >
              {t("takeFromCollection", { name: collection })}
            </Button>
          )}
          {count < total && (
            <Button size="xs" variant="subtle" color="gray" onClick={() => setSelected("all")}>
              {t("selectAll", { count: formatNumber(total) })}
            </Button>
          )}
        </Group>
      )}
      <ErrorAlert error={take.error} />
      <QueryView query={games}>
        {({ items, total }) =>
          total === 0 ? (
            filtered ? (
              <Text c="dimmed">{t("foundNoMatch")}</Text>
            ) : (
              <Stack align="flex-start">
                <Text c="dimmed">{t("emptyLibrary")}</Text>
                <Button component={Link} to="/import" variant="default">
                  {t("goToImport")}
                </Button>
              </Stack>
            )
          ) : (
            <>
              {view === "grid" ? <Grid items={items} pick={pick} /> : <List items={items} pick={pick} />}
              {pages > 1 && (
                <Pagination
                  total={pages}
                  value={page}
                  onChange={(value) => {
                    set("page", String(value));
                    window.scrollTo(0, 0);
                  }}
                />
              )}
            </>
          )
        }
      </QueryView>
      {collecting && (
        <AddToCollectionModal
          count={formatNumber(count)}
          selection={selection}
          onClose={() => setCollecting(false)}
          onDone={() => {
            setCollecting(false);
            setSelected(null);
          }}
        />
      )}
      {adding && <AddGameModal onClose={() => setAdding(false)} />}
    </Stack>
  );
}

function viewLabel(Icon: LucideIcon, label: string) {
  return (
    <Center h={20} title={label}>
      <Icon size={16} strokeWidth={1.5} aria-hidden />
      <VisuallyHidden>{label}</VisuallyHidden>
    </Center>
  );
}

interface Pick {
  has: (id: number) => boolean;
  toggle: (id: number) => void;
}

function Grid({ items, pick }: { items: GameListItem[]; pick?: Pick }) {
  return (
    <div className="cover-grid">
      {items.map((game) => (
        <Tile key={game.id} game={game} pick={pick}>
          <Cover file={game.cover} title={game.title} platformId={game.releases[0]?.platform_id} />
          <Text className="game-tile-title" size="sm" lh="20px" fw={500} lineClamp={2} mt={8}>
            {game.title}
          </Text>
          {game.year && (
            <Text size="xs" lh="16px" c="dimmed" className="tabular">
              {game.year}
            </Text>
          )}
          <Box mt={8}>
            <PlatformStatuses releases={game.releases} />
          </Box>
        </Tile>
      ))}
    </div>
  );
}

/** Leads to the game, or selects it. */
function Tile(props: { game: GameListItem; pick?: Pick; children: ReactNode }) {
  const { game, pick } = props;
  if (!pick)
    return (
      <UnstyledButton className="game-tile" component={Link} to={`/library/${game.id}`}>
        {props.children}
      </UnstyledButton>
    );
  return (
    <UnstyledButton
      className="game-tile"
      data-picking
      role="checkbox"
      aria-checked={pick.has(game.id)}
      onClick={() => pick.toggle(game.id)}
    >
      <Checkbox.Indicator className="game-tile-check" checked={pick.has(game.id)} />
      {props.children}
    </UnstyledButton>
  );
}

function List({ items, pick }: { items: GameListItem[]; pick?: Pick }) {
  const { t } = useI18n();
  return (
    <ListTable minWidth={600} selectable={!!pick}>
      <Table.Thead>
        <Table.Tr>
          {pick && <Table.Th w={40} />}
          <Table.Th>{t("title")}</Table.Th>
          <Table.Th>{t("year")}</Table.Th>
          <Table.Th>{t("platforms")}</Table.Th>
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {items.map((game) => (
          <Table.Tr key={game.id}>
            {pick && (
              <Table.Td>
                <Checkbox
                  aria-label={t("selectRow", { name: game.title })}
                  checked={pick.has(game.id)}
                  onChange={() => pick.toggle(game.id)}
                />
              </Table.Td>
            )}
            <Table.Td>
              <Anchor component={Link} to={`/library/${game.id}`} size="sm">
                {game.title}
              </Anchor>
            </Table.Td>
            <Table.Td className="tabular">{game.year}</Table.Td>
            <Table.Td>
              <PlatformStatuses releases={game.releases} />
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </ListTable>
  );
}
