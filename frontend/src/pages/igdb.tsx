import {
  Anchor, Button, Checkbox, Group, Loader, Modal, Stack, Text, TextInput, UnstyledButton,
} from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import {
  api, type Candidate, type IgdbSettings, type MetadataSource, type TgdbSettings,
} from "../api";
import { ErrorAlert } from "../components";
import { useI18n } from "../i18n";
import { usePlatforms } from "./PlatformsPage";

export function useIgdb() {
  return useQuery({
    queryKey: ["igdb"],
    queryFn: () => api.get<IgdbSettings>("/settings/igdb"),
  });
}

export function useTgdb() {
  return useQuery({
    queryKey: ["tgdb"],
    queryFn: () => api.get<TgdbSettings>("/settings/thegamesdb"),
  });
}

/** Sets the entry of a game, or takes it away with `null`. */
export function useSetMatch(source: MetadataSource = "igdb") {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ game, choice }: {
      game: number;
      choice: { id: number; use_title?: boolean } | null;
    }) =>
      choice
        ? api.put(`/games/${game}/match`, { ...choice, source })
        : api.delete(`/games/${game}/match?source=${source}`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["units"] });
      return queryClient.invalidateQueries({ queryKey: ["games"] });
    },
  });
}

/** An entry of IGDB, to click on if it is the right one. */
export function CandidateButton(props: {
  candidate: Candidate;
  busy: boolean;
  disabled: boolean;
  onClick: () => void;
}) {
  return (
    <UnstyledButton className="candidate" disabled={props.disabled} onClick={props.onClick}>
      <CandidateContent candidate={props.candidate} busy={props.busy} />
    </UnstyledButton>
  );
}

/** An entry only to look at, with a remark below it. */
export function CandidateCard(props: { candidate: Candidate; children?: ReactNode }) {
  return (
    <div className="candidate">
      <CandidateContent candidate={props.candidate} busy={false}>
        {props.children}
      </CandidateContent>
    </div>
  );
}

function CandidateContent(props: { candidate: Candidate; busy: boolean; children?: ReactNode }) {
  const { t, language } = useI18n();
  const { candidate } = props;
  const platforms = usePlatforms();
  const names = candidate.platforms
    .map((slug) => platforms.data?.find((p) => p.slug === slug)?.name)
    .filter(Boolean);
  const percent = new Intl.NumberFormat(language, { style: "percent" }).format(candidate.score);
  return (
    <>
      <span className="candidate-cover">
        {candidate.cover_url && (
          <img src={candidate.cover_url} alt="" loading="lazy" referrerPolicy="no-referrer" />
        )}
        {props.busy && <Loader size="sm" className="candidate-busy" />}
      </span>
      <span className="candidate-text">
        <Text component="span" display="block" size="sm" lh="18px" fw={500} lineClamp={3}>
          {candidate.name}
        </Text>
        <Text component="span" display="block" size="xs" c="dimmed" className="tabular">
          {[candidate.year, t("similarity", { percent })].filter(Boolean).join(" · ")}
        </Text>
        <Text component="span" display="block" size="xs" c="dimmed" lineClamp={2}>
          {names.join(", ")}
        </Text>
        {props.children && (
          <Text component="span" display="block" size="xs" mt={4}>
            {props.children}
          </Text>
        )}
      </span>
    </>
  );
}

export function MatchModal(props: {
  gameId: number;
  title: string;
  matched: boolean;
  source?: MetadataSource;
  onClose: () => void;
}) {
  const source = props.source ?? "igdb";
  const { t } = useI18n();
  const [text, setText] = useState(props.title);
  const [search, setSearch] = useState(props.title);
  const [useTitle, setUseTitle] = useState(false);
  const found = useQuery({
    queryKey: ["candidates", source, props.gameId, search],
    queryFn: () =>
      api.get<Candidate[]>(
        `/games/${props.gameId}/candidates?source=${source}&search=${encodeURIComponent(search)}`,
      ),
    retry: false,
    staleTime: 60_000,
  });
  const set = useSetMatch(source);
  const submit = (choice: { id: number; use_title: boolean } | null) =>
    set.mutate({ game: props.gameId, choice }, { onSuccess: props.onClose });

  return (
    <Modal
      opened
      onClose={props.onClose}
      title={t(source === "tgdb" ? "findTgdb" : "findMatch")}
      size="xl"
    >
      <Stack>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            setSearch(text.trim());
          }}
        >
          <Group gap={8} align="flex-end" wrap="nowrap">
            <TextInput
              flex={1}
              label={t("title")}
              maxLength={200}
              required
              data-autofocus
              value={text}
              onChange={(event) => setText(event.currentTarget.value)}
            />
            <Button type="submit" variant="default" loading={found.isFetching}>
              {t("search")}
            </Button>
          </Group>
        </form>
        <Checkbox
          label={t("useTitle")}
          checked={useTitle}
          onChange={(event) => setUseTitle(event.currentTarget.checked)}
        />
        <ErrorAlert error={found.error ?? set.error} />
        {found.data?.length === 0 && <Text c="dimmed">{t("noResults")}</Text>}
        {found.data && found.data.length > 0 && (
          <div className="candidates">
            {found.data.map((candidate) => (
              <CandidateButton
                key={candidate.id}
                candidate={candidate}
                busy={set.isPending && set.variables.choice?.id === candidate.id}
                disabled={set.isPending}
                onClick={() => submit({ id: candidate.id, use_title: useTitle })}
              />
            ))}
          </div>
        )}
        {props.matched && (
          <Group>
            <Button
              size="xs"
              variant="subtle"
              color="red"
              disabled={set.isPending}
              onClick={() => submit(null)}
            >
              {t("removeMatch")}
            </Button>
          </Group>
        )}
      </Stack>
    </Modal>
  );
}

/** Where the user asks for a key of TheGamesDB. */
export function TgdbForumLink() {
  const { t } = useI18n();
  return (
    <Anchor href="https://forums.thegamesdb.net/" target="_blank" rel="noreferrer" underline="always">
      {t("tgdbForum")}
    </Anchor>
  );
}

/** The console where the user gets a key. */
export function ConsoleLink() {
  const { t } = useI18n();
  return (
    <Anchor href="https://dev.twitch.tv/console/apps" target="_blank" rel="noreferrer" underline="always">
      {t("igdbConsole")}
    </Anchor>
  );
}
