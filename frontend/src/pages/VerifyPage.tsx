import {
  Anchor, Button, FileButton, Group, Pagination, Select, Stack, Table, Text, Title,
} from "@mantine/core";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import {
  api, type AddedDats, type Dat, type Dump, type DumpSummary, type MissingTitles, type VerifiedUnits,
} from "../api";
import {
  ConfirmModal, ErrorAlert, ListTable, Note, PageHeader, QueryView, SearchInput,
} from "../components";
import { useI18n } from "../i18n";
import { useFileTask } from "./OrganizePage";
import { usePlatforms } from "./PlatformsPage";
import { DetailModal, DUMP_MARKS } from "./UnitModals";

const PAGE_SIZE = 50;
const DUMPS: (Dump | "open")[] = [
  "good", "bad", "partial", "unknown", "damaged", "unsupported", "open",
];
type View = Dump | "misnamed" | "missing";

export function VerifyPage() {
  const { t, formatNumber } = useI18n();
  const [params] = useSearchParams();
  const queryClient = useQueryClient();
  const task = useFileTask();
  const summary = useQuery({
    queryKey: ["verify", "summary"],
    queryFn: () => api.get<DumpSummary[]>("/verify"),
  });
  const start = useMutation({
    mutationFn: () => api.post("/verify"),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
  const add = useAddDats();
  const chosen = summary.data?.find((s) => String(s.platform_id) === params.get("platform"));
  const open = summary.data?.reduce((sum, s) => sum + (s.counts.open ?? 0), 0) ?? 0;

  if (chosen) return <PlatformView key={chosen.platform_id} summary={chosen} />;
  return (
    <Stack gap={24}>
      <PageHeader title={t("verify")}>
        <FileButton
          multiple
          accept=".dat,.xml,.zip"
          disabled={!!task}
          onChange={(files) => files.length > 0 && add.mutate(files)}
        >
          {(props) => (
            <Button
              {...props}
              variant={summary.data?.length === 0 ? "filled" : "default"}
              disabled={!!task}
              loading={add.isPending}
            >
              {t("addDat")}
            </Button>
          )}
        </FileButton>
        {!!summary.data?.length && (
          <Button
            variant={open > 0 ? "filled" : "default"}
            disabled={!!task || open === 0 || start.isPending}
            onClick={() => start.mutate()}
          >
            {t("startVerify")}
          </Button>
        )}
      </PageHeader>
      <ErrorAlert error={add.error ?? start.error} />
      {add.data && (
        <Text role="status" maw="64ch">
          {[
            t("datsAdded", { count: formatNumber(add.data.added.length) }),
            add.data.skipped > 0 && t("datsSkipped", { count: formatNumber(add.data.skipped) }),
            add.data.without_platform > 0 && t("datsUnclear"),
          ]
            .filter(Boolean)
            .join(" ")}
        </Text>
      )}
      {task && (
        <Text role="status" className="tabular">
          {t(task.phase ? `phase_${task.phase}` : "status_queued", {
            count: formatNumber(task.progress),
          })}
        </Text>
      )}
      <QueryView query={summary}>
        {(platforms) => (
          <>
            {platforms.length === 0 ? (
              <Text c="dimmed" maw="64ch">
                {t("verifyIntro")}
              </Text>
            ) : (
              <Stack>
                {!task && open > 0 && (
                  <Text c="dimmed" maw="64ch">
                    {t("verifyOpen", { count: formatNumber(open) })}
                  </Text>
                )}
                <Platforms platforms={platforms} />
              </Stack>
            )}
            <Dats />
          </>
        )}
      </QueryView>
    </Stack>
  );
}

/** Upload DAT files, one after the other, and add up what came of it. */
function useAddDats() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (files: File[]) => {
      const all: AddedDats = { added: [], skipped: 0, without_platform: 0 };
      for (const file of files) {
        const one = await api.post<AddedDats>(`/dats?name=${encodeURIComponent(file.name)}`, file);
        all.added.push(...one.added);
        all.skipped += one.skipped;
        all.without_platform += one.without_platform;
      }
      return all;
    },
    // Some may be in even if a later one was refused.
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["verify"] });
      queryClient.invalidateQueries({ queryKey: ["units"] });
      queryClient.invalidateQueries({ queryKey: ["games"] });
    },
  });
}

function Platforms({ platforms }: { platforms: DumpSummary[] }) {
  const { t, formatNumber } = useI18n();
  const names = usePlatforms();
  return (
    <ListTable minWidth={720}>
      <Table.Thead>
        <Table.Tr>
          <Table.Th>{t("platform")}</Table.Th>
          <Table.Th>{t("verifyResult")}</Table.Th>
          <Table.Th w="32%">{t("gamesPresent")}</Table.Th>
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {platforms.map((row) => (
          <Table.Tr key={row.platform_id}>
            <Table.Td>
              <Link className="plain-link" to={`/verify?platform=${row.platform_id}`}>
                {names.data?.find((p) => p.id === row.platform_id)?.name}
              </Link>
            </Table.Td>
            <Table.Td>
              <Group gap="4px 12px">
                {DUMPS.filter((dump) => row.counts[dump]).map((dump) => (
                  <Note key={dump} mark={DUMP_MARKS[dump]} title={t(`dumpHint_${dump}`)}>
                    <span className="tabular">{formatNumber(row.counts[dump] ?? 0)}</span>{" "}
                    {t(`dump_${dump}`)}
                  </Note>
                ))}
                {Object.keys(row.counts).length === 0 && (
                  <Text size="sm" c="dimmed">
                    {t("nothingToVerify")}
                  </Text>
                )}
              </Group>
            </Table.Td>
            <Table.Td data-label={t("gamesPresent")}>
              <span className="size-bar" data-wide>
                <span>
                  {row.present > 0 && (
                    <span style={{ width: `${(row.present / row.titles) * 100}%` }} />
                  )}
                </span>
                <span className="tabular">
                  {t("countOf", {
                    count: formatNumber(row.present),
                    total: formatNumber(row.titles),
                  })}
                </span>
              </span>
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </ListTable>
  );
}

function Dats() {
  const { t, formatNumber } = useI18n();
  const queryClient = useQueryClient();
  const platforms = usePlatforms();
  const [removing, setRemoving] = useState<Dat | null>(null);
  const dats = useQuery({
    queryKey: ["verify", "dats"],
    queryFn: () => api.get<Dat[]>("/dats"),
  });
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["units"] });
    queryClient.invalidateQueries({ queryKey: ["games"] });
    return queryClient.invalidateQueries({ queryKey: ["verify"] });
  };
  const assign = useMutation({
    mutationFn: ({ id, platform }: { id: number; platform: number }) =>
      api.patch(`/dats/${id}`, { platform_id: platform }),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: (id: number) => api.delete(`/dats/${id}`),
    onSuccess: () => {
      setRemoving(null);
      return refresh();
    },
  });
  if (!dats.data?.length) return null;
  return (
    <Stack>
      <Title order={3} size="h4">
        {t("dats")}
      </Title>
      <ErrorAlert error={assign.error} />
      <ListTable minWidth={720}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>{t("name")}</Table.Th>
            <Table.Th>{t("platform")}</Table.Th>
            <Table.Th ta="right">{t("datEntries")}</Table.Th>
            <Table.Th />
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {dats.data.map((dat) => (
            <Table.Tr key={dat.id}>
              <Table.Td>
                {dat.name}
                {dat.version && (
                  <Text size="sm" c="dimmed" className="tabular">
                    {dat.version}
                  </Text>
                )}
              </Table.Td>
              <Table.Td>
                <Select
                  aria-label={t("platform")}
                  placeholder={t("choosePlatform")}
                  searchable
                  allowDeselect={false}
                  disabled={assign.isPending}
                  data={platforms.data?.map((p) => ({ value: String(p.id), label: p.name }))}
                  value={dat.platform_id === null ? null : String(dat.platform_id)}
                  onChange={(value) =>
                    value && assign.mutate({ id: dat.id, platform: Number(value) })
                  }
                />
              </Table.Td>
              <Table.Td className="tabular number" data-label={t("datEntries")}>
                {formatNumber(dat.games)}
              </Table.Td>
              <Table.Td className="list-actions">
                <Button
                  size="compact-sm"
                  variant="subtle"
                  color="gray"
                  onClick={() => setRemoving(dat)}
                >
                  {t("remove")}
                </Button>
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </ListTable>
      {removing && (
        <ConfirmModal
          title={removing.name}
          text={t("removeDat")}
          error={remove.error}
          loading={remove.isPending}
          onConfirm={() => remove.mutate(removing.id)}
          onClose={() => {
            remove.reset();
            setRemoving(null);
          }}
        />
      )}
    </Stack>
  );
}

function PlatformView({ summary }: { summary: DumpSummary }) {
  const { t, formatNumber } = useI18n();
  const platforms = usePlatforms();
  const [params, setParams] = useSearchParams();
  const name = platforms.data?.find((p) => p.id === summary.platform_id)?.name ?? "";
  const counts: Partial<Record<View, number>> = {
    ...summary.counts,
    misnamed: summary.misnamed,
    missing: summary.titles - summary.present,
  };
  // What needs attention comes first, and the first of them is shown.
  const order: View[] = [
    "damaged", "bad", "partial", "unknown", "misnamed", "missing", "good", "unsupported",
  ];
  const views = order.filter((view) => counts[view]);
  const wanted = params.get("show") as View | null;
  const view = wanted && order.includes(wanted) ? wanted : views[0];
  return (
    <Stack gap={24}>
      <PageHeader title={name}>
        <Button component={Link} to="/verify" variant="default">
          {t("allPlatforms")}
        </Button>
      </PageHeader>
      {view === undefined ? (
        <Text c="dimmed">{t("nothingToVerify")}</Text>
      ) : (
        <>
          <Stack gap={8}>
            <Select
              aria-label={t("verifyResult")}
              w={{ base: "100%", sm: 320 }}
              allowDeselect={false}
              data={(views.includes(view) ? views : [view, ...views]).map((v) => ({
                value: v,
                label: `${t(`dump_${v}`)} (${formatNumber(counts[v] ?? 0)})`,
              }))}
              value={view}
              onChange={(value) =>
                setParams({ platform: String(summary.platform_id), show: value ?? "" })
              }
            />
            <Text size="sm" c="dimmed" maw="72ch">
              {t(`dumpHint_${view}`, { dat: "{dat}" })}{" "}
              {view === "misnamed" && (
                <Anchor component={Link} to="/organize" size="sm">
                  {t("organize")}
                </Anchor>
              )}
            </Text>
          </Stack>
          {view === "missing" ? (
            <Missing platform={summary.platform_id} />
          ) : (
            <Units key={view} platform={summary.platform_id} view={view} />
          )}
        </>
      )}
    </Stack>
  );
}

function Pages(props: { total: number; page: number; onChange: (page: number) => void }) {
  if (props.total <= PAGE_SIZE) return null;
  return (
    <Pagination
      total={Math.ceil(props.total / PAGE_SIZE)}
      value={props.page}
      onChange={(value) => {
        props.onChange(value);
        window.scrollTo(0, 0);
      }}
    />
  );
}

function Units({ platform, view }: { platform: number; view: View }) {
  const { t } = useI18n();
  const [page, setPage] = useState(1);
  const [detail, setDetail] = useState<number | null>(null);
  const query = `platform=${platform}&dump=${view}&limit=${PAGE_SIZE}&offset=${(page - 1) * PAGE_SIZE}`;
  const list = useQuery({
    queryKey: ["verify", "units", query],
    queryFn: () => api.get<VerifiedUnits>(`/verify/units?${query}`),
    placeholderData: keepPreviousData,
  });
  const named = view !== "unknown" && view !== "damaged" && view !== "unsupported";
  return (
    <QueryView query={list}>
      {(data) => (
        <Stack>
          <ListTable minWidth={720}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={named ? "50%" : undefined}>{t("files")}</Table.Th>
                {named && <Table.Th>{t("dumpName")}</Table.Th>}
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data.items.map((unit) => (
                <Table.Tr key={unit.id}>
                  <Table.Td>
                    {unit.game_title}
                    <div className="path">{unit.path}</div>
                  </Table.Td>
                  {named && (
                    <Table.Td data-label={t("dumpName")}>
                      {unit.dump_names.map((name) => (
                        <div key={name}>{name}</div>
                      ))}
                    </Table.Td>
                  )}
                  <Table.Td className="list-actions">
                    <Button
                      size="compact-sm"
                      variant="subtle"
                      color="gray"
                      onClick={() => setDetail(unit.id)}
                    >
                      {t("details")}
                    </Button>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </ListTable>
          <Pages total={data.total} page={page} onChange={setPage} />
          {detail !== null && <DetailModal id={detail} onClose={() => setDetail(null)} />}
        </Stack>
      )}
    </QueryView>
  );
}

function Missing({ platform }: { platform: number }) {
  const { t, formatNumber } = useI18n();
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [region, setRegion] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const params = new URLSearchParams({
    platform: String(platform),
    region: region ?? "",
    search,
    limit: String(PAGE_SIZE),
    offset: String((page - 1) * PAGE_SIZE),
  }).toString();
  const list = useQuery({
    queryKey: ["verify", "missing", params],
    queryFn: () => api.get<MissingTitles>(`/verify/missing?${params}`),
    placeholderData: keepPreviousData,
  });
  const wish = useMutation({
    mutationFn: (title: string) => api.post("/games", { title, platform_ids: [platform] }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["games"] });
      return queryClient.invalidateQueries({ queryKey: ["verify", "missing"] });
    },
  });
  return (
    <QueryView query={list}>
      {(data) => (
        <Stack>
          <Group>
            <SearchInput
              value={search}
              onChange={(value) => {
                setSearch(value);
                setPage(1);
              }}
            />
            <Select
              aria-label={t("regions")}
              placeholder={t("allRegions")}
              clearable
              searchable
              data={data.regions}
              value={region}
              onChange={(value) => {
                setRegion(value);
                setPage(1);
              }}
            />
            <Text size="sm" c="dimmed" className="tabular">
              {t("gameCount", { count: formatNumber(data.total) })}
            </Text>
          </Group>
          <ErrorAlert error={wish.error} />
          {data.total === 0 ? (
            <Text c="dimmed">{t("noResults")}</Text>
          ) : (
            <ListTable minWidth={640}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>{t("title")}</Table.Th>
                  <Table.Th>{t("regions")}</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.items.map((item) => (
                  <Table.Tr key={item.title}>
                    <Table.Td title={item.dumps.join("\n")}>{item.title}</Table.Td>
                    <Table.Td data-label={t("regions")}>{item.regions.join(", ")}</Table.Td>
                    <Table.Td className="list-actions">
                      {item.wanted ? (
                        <Note mark="wanted">{t("rel_wanted")}</Note>
                      ) : (
                        <Button
                          size="compact-sm"
                          variant="subtle"
                          color="gray"
                          disabled={wish.isPending}
                          onClick={() => wish.mutate(item.title)}
                        >
                          {t("wishForIt")}
                        </Button>
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </ListTable>
          )}
          <Pages total={data.total} page={page} onChange={setPage} />
        </Stack>
      )}
    </QueryView>
  );
}
