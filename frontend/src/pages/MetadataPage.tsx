import { Anchor, Button, Group, Pagination, SegmentedControl, Stack, Text } from "@mantine/core";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api, type MatchCounts, type OpenMatch } from "../api";
import { ErrorAlert, PageHeader, QueryView } from "../components";
import { useI18n } from "../i18n";
import { isActive, useTasks } from "../tasks";
import { CandidateButton, MatchModal, useIgdb, useSetMatch, useTgdb } from "./igdb";
import { usePlatforms } from "./PlatformsPage";

const PAGE_SIZE = 20;

export function MetadataPage() {
  const { t, formatNumber } = useI18n();
  const queryClient = useQueryClient();
  const igdb = useIgdb();
  const tgdb = useTgdb();
  const tasks = useTasks();
  const running = tasks.data?.find((task) => task.kind === "metadata" && isActive(task));
  const anyConfigured = !!igdb.data?.configured || !!tgdb.data?.configured;
  const counts = useQuery({
    queryKey: ["games", "match-counts"],
    queryFn: () => api.get<MatchCounts>("/matches/counts"),
    refetchInterval: running ? 3000 : false,
    enabled: anyConfigured,
  });
  const lookup = useMutation({
    mutationFn: (again: boolean) => api.post("/matches/lookup", { again }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["games"] });
      return queryClient.invalidateQueries({ queryKey: ["tasks"] });
    },
  });
  const data = counts.data;
  const open = data ? data.unsure + data.none : 0;
  const waiting = data ? (igdb.data?.configured ? data.waiting : 0) + data.to_complete : 0;
  const [before, after] = t("noSourceYet", { link: "\n" }).split("\n");

  return (
    <Stack gap={24}>
      <PageHeader title={t("metadata")}>
        {anyConfigured && open > 0 && (
          <Button
            variant="default"
            disabled={!!running || lookup.isPending}
            onClick={() => lookup.mutate(true)}
          >
            {t("lookupAgain")}
          </Button>
        )}
        {anyConfigured && waiting > 0 && !running && (
          <Button loading={lookup.isPending} onClick={() => lookup.mutate(false)}>
            {t("lookupStart", { count: formatNumber(waiting) })}
          </Button>
        )}
      </PageHeader>
      {running && (
        <Text role="status" className="tabular">
          {running.phase
            ? t(`phase_${running.phase}`, { count: formatNumber(running.progress) })
            : t("status_queued")}
        </Text>
      )}
      <ErrorAlert error={lookup.error ?? counts.error} />
      {igdb.isSuccess && tgdb.isSuccess && !anyConfigured && (
        <Text maw="64ch">
          {before}
          <Anchor component={Link} to="/settings/metadata" underline="always">
            {t("settings_metadata")}
          </Anchor>
          {after}
        </Text>
      )}
      {anyConfigured && data && (
        <Stack gap={4}>
          {igdb.data?.configured && (
            <Text size="sm" className="tabular">
              IGDB:{" "}
              {t("matchCounts", {
                matched: formatNumber(data.matched),
                waiting: formatNumber(data.waiting),
              })}
            </Text>
          )}
          {tgdb.data?.configured && (
            <Text size="sm" className="tabular">
              TheGamesDB:{" "}
              {t("tgdbCounts", {
                completed: formatNumber(data.completed),
                waiting: formatNumber(data.to_complete),
              })}
            </Text>
          )}
        </Stack>
      )}
      {igdb.data?.configured && data && <OpenMatches counts={data} running={!!running} />}
    </Stack>
  );
}

function OpenMatches({ counts, running }: { counts: MatchCounts; running: boolean }) {
  const { t, formatNumber } = useI18n();
  const [state, setState] = useState<"unsure" | "none">(
    counts.unsure === 0 && counts.none > 0 ? "none" : "unsure",
  );
  const [page, setPage] = useState(1);
  const matches = useQuery({
    queryKey: ["games", "matches", state, page],
    queryFn: () =>
      api.get<{ total: number; items: OpenMatch[] }>(
        `/matches?state=${state}&limit=${PAGE_SIZE}&offset=${(page - 1) * PAGE_SIZE}`,
      ),
    placeholderData: keepPreviousData,
    refetchInterval: running ? 3000 : false,
  });
  const pages = Math.max(1, Math.ceil((matches.data?.total ?? 0) / PAGE_SIZE));
  const beyondEnd = !!matches.data && !matches.isPlaceholderData && page > pages;
  useEffect(() => {
    if (beyondEnd) setPage(pages);
  }, [beyondEnd, pages]);

  return (
    <Stack>
      <SegmentedControl
        w="fit-content"
        value={state}
        onChange={(value) => {
          setState(value as typeof state);
          setPage(1);
        }}
        data={(["unsure", "none"] as const).map((value) => ({
          value,
          label: t(`match_${value}`, { count: formatNumber(counts[value]) }),
        }))}
      />
      <QueryView query={matches}>
        {({ items, total }) =>
          total === 0 ? (
            <Text c="dimmed">{t(state === "unsure" ? "nothingUnsure" : "nothingNone")}</Text>
          ) : (
            <>
              <Text size="sm" c="dimmed">
                {t(state === "unsure" ? "unsureHint" : "noneHint")}
              </Text>
              <div>
                {items.map((match) => (
                  <OpenRow key={match.game_id} match={match} />
                ))}
              </div>
              {pages > 1 && (
                <Pagination
                  total={pages}
                  value={page}
                  onChange={(value) => {
                    setPage(value);
                    window.scrollTo(0, 0);
                  }}
                />
              )}
            </>
          )
        }
      </QueryView>
    </Stack>
  );
}

function OpenRow({ match }: { match: OpenMatch }) {
  const { t } = useI18n();
  const platforms = usePlatforms();
  const set = useSetMatch();
  const [searching, setSearching] = useState(false);
  const names = match.platform_ids.map((id) => platforms.data?.find((p) => p.id === id)?.name);
  return (
    <section className="open-match">
      <Group justify="space-between" align="flex-start" gap="8px 16px">
        <div>
          <Anchor component={Link} to={`/library/${match.game_id}`} fw={500}>
            {match.title}
          </Anchor>
          <Text size="sm" c="dimmed">
            {[match.year, names.join(", ")].filter(Boolean).join(" · ")}
          </Text>
        </div>
        <Group gap={8}>
          <Button size="xs" variant="default" onClick={() => setSearching(true)}>
            {t("searchOther")}
          </Button>
          <Button
            size="xs"
            variant="subtle"
            color="gray"
            disabled={set.isPending}
            onClick={() => set.mutate({ game: match.game_id, choice: null })}
          >
            {t(match.candidates.length > 0 ? "noneOfThese" : "noEntry")}
          </Button>
        </Group>
      </Group>
      <ErrorAlert error={set.error} />
      {match.candidates.length > 0 && (
        <div className="candidates">
          {match.candidates.map((candidate) => (
            <CandidateButton
              key={candidate.id}
              candidate={candidate}
              busy={set.isPending && set.variables.choice?.id === candidate.id}
              disabled={set.isPending}
              onClick={() => set.mutate({ game: match.game_id, choice: { id: candidate.id } })}
            />
          ))}
        </div>
      )}
      {searching && (
        <MatchModal
          gameId={match.game_id}
          title={match.title}
          matched={false}
          onClose={() => setSearching(false)}
        />
      )}
    </section>
  );
}
