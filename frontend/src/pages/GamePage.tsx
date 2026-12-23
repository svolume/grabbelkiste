import {
  ActionIcon, Anchor, Button, FileButton, Group, Menu, Modal, Paper, Select, Stack, Table, TagsInput,
  Text, Textarea, TextInput, Title,
} from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Ellipsis } from "lucide-react";
import { Fragment, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import {
  api, type GameDetail, type GameMetadata, type GamePage as GameList, type Release, type Unit,
} from "../api";
import { ConfirmModal, ErrorAlert, QueryView } from "../components";
import { useI18n } from "../i18n";
import { collectionLink, GameCollectionsModal } from "./CollectionsPage";
import { MatchModal, useIgdb, useTgdb } from "./igdb";
import { Cover, StatusLabel, YearInput } from "./library";
import { usePlatforms } from "./PlatformsPage";
import { useFileTask } from "./OrganizePage";
import { useTrashAction } from "./TrashPage";
import { DetailModal, UnitNotes, useUnitTexts, VersionModal } from "./UnitModals";

export function GamePage() {
  const { id } = useParams();
  const { t } = useI18n();
  const game = useQuery({
    queryKey: ["games", "detail", id],
    queryFn: () => api.get<GameDetail>(`/games/${id}`),
  });
  return (
    <Stack gap={24}>
      <Anchor component={Link} to="/library" size="sm" c="dimmed" w="fit-content">
        <Group gap={8}>
          <ArrowLeft size={16} strokeWidth={1.5} aria-hidden />
          {t("back")}
        </Group>
      </Anchor>
      <QueryView query={game}>{(data) => <Game key={data.id} game={data} />}</QueryView>
    </Stack>
  );
}

type Dialog = "collections" | "match" | "edit" | "merge" | "delete" | "wish" | "tgdb" | null;

function Game({ game }: { game: GameDetail }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const igdb = useIgdb();
  const tgdb = useTgdb();
  const [dialog, setDialog] = useState<Dialog>(null);
  const close = () => setDialog(null);
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["units"] });
    return queryClient.invalidateQueries({ queryKey: ["games"] });
  };
  // For when this game is gone: asking for it again would only fail.
  const refreshOthers = () => {
    queryClient.invalidateQueries({ queryKey: ["units"] });
    return queryClient.invalidateQueries({
      queryKey: ["games"],
      predicate: ({ queryKey }) => !(queryKey[1] === "detail" && queryKey[2] === String(game.id)),
    });
  };
  const cover = useMutation({
    mutationFn: (file: File | null) =>
      file ? api.put(`/games/${game.id}/cover`, file) : api.delete(`/games/${game.id}/cover`),
    onSuccess: refresh,
  });
  const release = useMutation({
    mutationFn: ({ wish, units }: { wish?: number; units?: number[] }) =>
      wish !== undefined
        ? api.delete(`/wishes/${wish}`)
        : api.post("/units/unassign", { ids: units }),
    onSuccess: async () => {
      // The game goes away with its last file or wish, unless it was edited by hand.
      const still = await api.get(`/games/${game.id}`).then(
        () => true,
        () => false,
      );
      if (still) return refresh();
      navigate("/library");
      return refreshOthers();
    },
  });
  const remove = useMutation({
    mutationFn: () => api.delete(`/games/${game.id}`),
    onSuccess: () => {
      navigate("/library");
      return refreshOthers();
    },
  });

  return (
    <>
      <Group align="flex-start" gap="xl">
        <Stack w={200} gap={8}>
          <Cover
            file={game.cover}
            title={game.title}
            platformId={game.releases[0]?.platform_id}
          />
          <FileButton
            accept="image/jpeg,image/png,image/webp"
            onChange={(file) => file && cover.mutate(file)}
          >
            {(props) => (
              <Button
                {...props}
                size="xs"
                variant="subtle"
                color="gray"
                loading={cover.isPending}
              >
                {t(game.cover ? "replaceCover" : "uploadCover")}
              </Button>
            )}
          </FileButton>
          {game.cover && (
            <Button
              size="xs"
              variant="subtle"
              color="gray"
              disabled={cover.isPending}
              onClick={() => cover.mutate(null)}
            >
              {t("removeCover")}
            </Button>
          )}
          <ErrorAlert error={cover.error} />
        </Stack>
        <Stack flex={1} miw={280}>
          <div>
            <Title order={2} style={{ overflowWrap: "anywhere" }}>
              {game.title}
            </Title>
            <Text c="dimmed">
              {[game.year, game.genres.join(", ")].filter(Boolean).join(" · ")}
            </Text>
          </div>
          {game.alt_titles.length > 0 && (
            <Text size="sm" c="dimmed">
              {t("altTitles")}: {game.alt_titles.join(", ")}
            </Text>
          )}
          {game.collections.length > 0 && (
            <Text size="sm" c="dimmed">
              {t("collections")}:{" "}
              {game.collections.map((name, index) => (
                <Fragment key={name}>
                  {index > 0 && ", "}
                  <Anchor component={Link} to={collectionLink(name)} size="sm">
                    {name}
                  </Anchor>
                </Fragment>
              ))}
            </Text>
          )}
          {game.description && (
            <Text maw="70ch" style={{ whiteSpace: "pre-line" }}>
              {game.description}
            </Text>
          )}
          {game.igdb_url && (
            <Text size="sm" c="dimmed">
              {t("igdbEntry")}{" "}
              <Anchor href={game.igdb_url} target="_blank" rel="noreferrer" size="sm">
                {game.igdb_name}
              </Anchor>
            </Text>
          )}
          {game.tgdb_url && (
            <Text size="sm" c="dimmed">
              {t("tgdbEntry")}{" "}
              <Anchor href={game.tgdb_url} target="_blank" rel="noreferrer" size="sm">
                {game.tgdb_name}
              </Anchor>
            </Text>
          )}
          <Group gap="xs">
            <Button size="xs" variant="default" onClick={() => setDialog("edit")}>
              {t("edit")}
            </Button>
            <Button size="xs" variant="default" onClick={() => setDialog("collections")}>
              {t("collections")}
            </Button>
            {igdb.data?.configured && (
              <Button size="xs" variant="default" onClick={() => setDialog("match")}>
                {t(game.igdb_name ? "changeMatch" : "findMatch")}
              </Button>
            )}
            {tgdb.data?.configured && (
              <Button size="xs" variant="default" onClick={() => setDialog("tgdb")}>
                {t(game.tgdb_name ? "changeTgdb" : "findTgdb")}
              </Button>
            )}
            <Button size="xs" variant="default" onClick={() => setDialog("wish")}>
              {t("addWish")}
            </Button>
            <Button size="xs" variant="default" onClick={() => setDialog("merge")}>
              {t("merge")}
            </Button>
            <Button
              size="xs"
              variant="subtle"
              color="red"
              onClick={() => {
                remove.reset();
                setDialog("delete");
              }}
            >
              {t("removeGame")}
            </Button>
          </Group>
        </Stack>
      </Group>

      <ErrorAlert error={release.error} />
      {game.releases.length === 0 && <Text c="dimmed">{t("noReleases")}</Text>}
      {game.releases.map((item) => (
        <ReleaseCard
          key={item.id}
          release={item}
          busy={release.isPending}
          onRemoveWish={() => release.mutate({ wish: item.id })}
          onUnassign={(unit) => release.mutate({ units: [unit.id] })}
          onChanged={refresh}
        />
      ))}

      {dialog === "match" && (
        <MatchModal
          gameId={game.id}
          title={game.title}
          matched={game.igdb_name !== null}
          onClose={close}
        />
      )}
      {dialog === "tgdb" && (
        <MatchModal
          gameId={game.id}
          title={game.title}
          matched={game.tgdb_name !== null}
          source="tgdb"
          onClose={close}
        />
      )}
      {dialog === "collections" && (
        <GameCollectionsModal game={game} onClose={close} onSaved={refresh} />
      )}
      {dialog === "edit" && <EditGameModal game={game} onClose={close} onSaved={refresh} />}
      {dialog === "wish" && <WishModal game={game} onClose={close} onSaved={refresh} />}
      {dialog === "merge" && <MergeModal game={game} onClose={close} onMerged={refreshOthers} />}
      {dialog === "delete" && (
        <ConfirmModal
          title={game.title}
          text={t("confirmRemoveGame")}
          error={remove.error}
          loading={remove.isPending}
          onConfirm={() => remove.mutate()}
          onClose={close}
        />
      )}
    </>
  );
}

function ReleaseCard(props: {
  release: Release;
  busy: boolean;
  onRemoveWish: () => void;
  onUnassign: (unit: Unit) => void;
  onChanged: () => void;
}) {
  const { t, formatBytes } = useI18n();
  const { release } = props;
  const platforms = usePlatforms();
  const texts = useUnitTexts();
  const [detailId, setDetailId] = useState<number | null>(null);
  const [editing, setEditing] = useState<Unit | null>(null);
  const version = [
    release.regions.join(", "),
    release.edition,
    release.version && t("currentVersion", { version: release.version }),
  ]
    .filter(Boolean)
    .join(" · ");
  // The steps in use, joined by a line. The server lists them in order.
  const steps = release.units.filter((u) => !u.outdated && u.chain_position !== null);
  const base = release.units.find((u) => !u.outdated && u.role === "base");
  const chain = steps.length > 0 ? [...(base ? [base] : []), ...steps] : [];
  const gapBefore = (unit: Unit) =>
    steps.includes(unit) && unit.from_version !== null && release.gaps.includes(unit.from_version)
      ? unit.from_version
      : null;
  const shownGaps = steps.map(gapBefore);
  const otherGaps = release.gaps.filter((gap) => !shownGaps.includes(gap));
  const fileTask = useFileTask();
  const trash = useTrashAction();
  const setRule = useMutation({
    mutationFn: (version_rule: string | null) =>
      api.patch(`/releases/${release.id}`, { version_rule }),
    onSuccess: props.onChanged,
  });

  return (
    <Paper withBorder p="md">
      <Group justify="space-between" mb={release.units.length > 0 ? "xs" : 0}>
        <Group gap="sm">
          <Title order={3} size="h4">
            {platforms.data?.find((p) => p.id === release.platform_id)?.name}
          </Title>
          {version && <Text c="dimmed">{version}</Text>}
          <StatusLabel status={release.status} />
        </Group>
        {release.status === "wanted" && (
          <Button
            size="xs"
            variant="subtle"
            color="gray"
            disabled={props.busy}
            onClick={props.onRemoveWish}
          >
            {t("removeWish")}
          </Button>
        )}
        {release.units.length > 0 && (
          <Select
            aria-label={t("versionRule")}
            size="xs"
            w={240}
            allowDeselect={false}
            disabled={setRule.isPending}
            data={[
              {
                value: "auto",
                label: t(`rule_auto_${release.automatic_rule}`),
              },
              { value: "latest", label: t("rule_latest") },
              { value: "chain", label: t("rule_chain") },
            ]}
            value={release.version_rule ?? "auto"}
            onChange={(value) => setRule.mutate(value === "auto" ? null : value)}
          />
        )}
      </Group>
      <ErrorAlert error={setRule.error ?? trash.error} />
      {otherGaps.map((gap) => (
        <Text key={gap} size="sm" c="var(--ga-partial)">
          {t("gap", { version: gap })}
        </Text>
      ))}
      {release.units.length > 0 && (
        <div className="files-scroll">
          <Table className="files" verticalSpacing={0}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={136}>{t("role")}</Table.Th>
                <Table.Th w={136}>{t("version")}</Table.Th>
                <Table.Th>{t("files")}</Table.Th>
                <Table.Th w={96} ta="right">
                  {t("size")}
                </Table.Th>
                <Table.Th w={144} />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {release.units.map((unit) => {
                const gap = gapBefore(unit);
                const inChain = chain.includes(unit);
                return (
                  <Fragment key={unit.id}>
                    {gap !== null && (
                      <Table.Tr>
                        <Table.Td
                          colSpan={5}
                          className="chain-cell"
                          data-gap
                          data-first={unit === chain[0] || undefined}
                        >
                          {t("gapStep", { version: gap })}
                        </Table.Td>
                      </Table.Tr>
                    )}
                    <Table.Tr c={unit.outdated ? "dimmed" : undefined}>
                      <Table.Td
                        className={inChain ? "chain-cell" : undefined}
                        data-first={(unit === chain[0] && gap === null) || undefined}
                        data-last={unit === chain[chain.length - 1] || undefined}
                      >
                        {texts.role(unit)}
                        {unit.chain_position !== null && (
                          <Text size="xs" c="dimmed">
                            {t("chainStep", { number: String(unit.chain_position) })}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td className="tabular">{texts.version(unit)}</Table.Td>
                      <Table.Td>
                        <div className="path">{unit.path}</div>
                        <Group gap="4px 12px">
                          <UnitNotes unit={unit} />
                        </Group>
                      </Table.Td>
                      <Table.Td ta="right" className="tabular" style={{ whiteSpace: "nowrap" }}>
                        {formatBytes(unit.size)}
                      </Table.Td>
                      <Table.Td className="file-actions">
                        <Group gap={4} justify="flex-end" wrap="nowrap">
                          <Button
                            size="compact-sm"
                            variant="subtle"
                            color="gray"
                            onClick={() => setDetailId(unit.id)}
                          >
                            {t("details")}
                          </Button>
                          <Menu position="bottom-end" shadow="sm">
                            <Menu.Target>
                              <ActionIcon
                                variant="subtle"
                                color="gray"
                                aria-label={`${t("moreActions")}: ${unit.path}`}
                              >
                                <Ellipsis size={16} strokeWidth={1.5} aria-hidden />
                              </ActionIcon>
                            </Menu.Target>
                            <Menu.Dropdown>
                              <Menu.Item onClick={() => setEditing(unit)}>
                                {t("editVersion")}
                              </Menu.Item>
                              <Menu.Item
                                disabled={props.busy}
                                onClick={() => props.onUnassign(unit)}
                              >
                                {t("unassign")}
                              </Menu.Item>
                              {unit.outdated && !unit.missing && (
                                <Menu.Item
                                  disabled={!!fileTask || trash.isPending}
                                  onClick={() =>
                                    trash.mutate({ path: "/trash", body: { ids: [unit.id] } })
                                  }
                                >
                                  {t("toTrash")}
                                </Menu.Item>
                              )}
                            </Menu.Dropdown>
                          </Menu>
                        </Group>
                      </Table.Td>
                    </Table.Tr>
                  </Fragment>
                );
              })}
            </Table.Tbody>
          </Table>
        </div>
      )}
      {detailId !== null && <DetailModal id={detailId} onClose={() => setDetailId(null)} />}
      {editing && (
        <VersionModal
          unit={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            props.onChanged();
          }}
        />
      )}
    </Paper>
  );
}

interface DialogProps {
  game: GameDetail;
  onClose: () => void;
  onSaved: () => Promise<void>;
}

function DialogButtons(props: {
  label: string;
  loading: boolean;
  disabled?: boolean;
  onClose: () => void;
}) {
  const { t } = useI18n();
  return (
    <Group justify="flex-end">
      <Button variant="default" onClick={props.onClose}>
        {t("cancel")}
      </Button>
      <Button type="submit" loading={props.loading} disabled={props.disabled}>
        {props.label}
      </Button>
    </Group>
  );
}

function EditGameModal({ game, onClose, onSaved }: DialogProps) {
  const { t } = useI18n();
  // Only what was touched is sent: it counts as set by hand from then on.
  const [changes, setChanges] = useState<Partial<GameMetadata>>({});
  const form = { ...game, ...changes };
  const patch = (change: Partial<GameMetadata>) => setChanges((old) => ({ ...old, ...change }));
  const save = useMutation({
    mutationFn: () => api.patch(`/games/${game.id}`, changes),
    onSuccess: () => {
      onClose();
      return onSaved();
    },
  });

  return (
    <Modal opened onClose={onClose} title={t("editGame")} size="lg">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (Object.keys(changes).length === 0) onClose();
          else save.mutate();
        }}
      >
        <Stack>
          <TextInput
            label={t("title")}
            required
            maxLength={512}
            data-autofocus
            value={form.title}
            onChange={(event) => patch({ title: event.currentTarget.value })}
          />
          <YearInput value={form.year} onChange={(year) => patch({ year })} />
          <TagsInput
            label={t("genres")}
            description={t("extensionsHint")}
            value={form.genres}
            onChange={(genres) => patch({ genres })}
          />
          <TagsInput
            label={t("altTitles")}
            description={t("altTitlesHint")}
            splitChars={[]}
            value={form.alt_titles}
            onChange={(alt_titles) => patch({ alt_titles })}
          />
          <Textarea
            label={t("description")}
            autosize
            minRows={4}
            maxRows={12}
            maxLength={20000}
            value={form.description ?? ""}
            onChange={(event) => patch({ description: event.currentTarget.value })}
          />
          <ErrorAlert error={save.error} />
          <DialogButtons label={t("save")} loading={save.isPending} onClose={onClose} />
        </Stack>
      </form>
    </Modal>
  );
}

function WishModal({ game, onClose, onSaved }: DialogProps) {
  const { t } = useI18n();
  const platforms = usePlatforms();
  const taken = new Set(game.releases.map((r) => r.platform_id));
  const [platform, setPlatform] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => api.post(`/games/${game.id}/wishes`, { platform_id: Number(platform) }),
    onSuccess: () => {
      onClose();
      return onSaved();
    },
  });
  return (
    <Modal opened onClose={onClose} title={t("addWish")}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Stack>
          <Select
            label={t("platform")}
            searchable
            data-autofocus
            data={
              platforms.data
                ?.filter((p) => !taken.has(p.id))
                .map((p) => ({ value: String(p.id), label: p.name })) ?? []
            }
            value={platform}
            onChange={setPlatform}
          />
          <ErrorAlert error={save.error} />
          <DialogButtons
            label={t("add")}
            loading={save.isPending}
            disabled={!platform}
            onClose={onClose}
          />
        </Stack>
      </form>
    </Modal>
  );
}

function MergeModal(props: {
  game: GameDetail;
  onClose: () => void;
  onMerged: () => Promise<void>;
}) {
  const { t } = useI18n();
  const { game, onClose } = props;
  const navigate = useNavigate();
  const [search, setSearch] = useState("");
  const [debounced] = useDebouncedValue(search.trim(), 200);
  const [target, setTarget] = useState<{ value: string; label: string } | null>(null);
  const games = useQuery({
    queryKey: ["games", "merge", debounced],
    queryFn: () => api.get<GameList>(`/games?limit=20&search=${encodeURIComponent(debounced)}`),
  });
  const options = (games.data?.items ?? [])
    .filter((g) => g.id !== game.id)
    .map((g) => ({ value: String(g.id), label: g.year ? `${g.title} (${g.year})` : g.title }));
  // The chosen game has to stay in the list, or its name would disappear.
  if (target && !options.some((o) => o.value === target.value)) options.unshift(target);
  const merge = useMutation({
    mutationFn: () => api.post(`/games/${game.id}/merge`, { target_id: Number(target?.value) }),
    onSuccess: () => {
      navigate(`/library/${target?.value}`, { replace: true });
      return props.onMerged();
    },
  });

  return (
    <Modal opened onClose={onClose} title={t("merge")}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          merge.mutate();
        }}
      >
        <Stack>
          <Text size="sm">{t("mergeHint", { title: game.title })}</Text>
          <Select
            label={t("mergeInto")}
            placeholder={t("typeToSearch")}
            searchable
            data-autofocus
            data={options}
            filter={({ options: all }) => all}
            searchValue={search}
            onSearchChange={setSearch}
            value={target?.value ?? null}
            onChange={(_, option) => setTarget(option)}
          />
          <ErrorAlert error={merge.error} />
          <DialogButtons
            label={t("merge")}
            loading={merge.isPending}
            disabled={!target}
            onClose={onClose}
          />
        </Stack>
      </form>
    </Modal>
  );
}
