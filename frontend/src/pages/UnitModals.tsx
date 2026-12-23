import {
  Autocomplete, Button, Checkbox, Group, Modal, NumberInput, Select, Stack, Table, TagsInput, Text,
  TextInput, Title,
} from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import {
  api, type Dump, type ExtraKind, type Selection, type Unit, type UnitChanges, type UnitDetail,
} from "../api";
import { ErrorAlert, Note, QueryView } from "../components";
import { useI18n } from "../i18n";
import { usePlatforms } from "./PlatformsPage";

const ROLES: Unit["role"][] = ["base", "update", "patch", "dlc", "extra"];
const EXTRA_KINDS: ExtraKind[] = ["manual", "soundtrack", "artbook", "wallpaper", "video", "other"];

export function useUnitTexts() {
  const { t } = useI18n();
  const platforms = usePlatforms();
  return {
    platform: (unit: Unit) =>
      unit.platform_id === null
        ? t("noPlatform")
        : platforms.data?.find((p) => p.id === unit.platform_id)?.name,
    version: (unit: Unit) =>
      unit.from_version ? `${unit.from_version} → ${unit.version}` : unit.version,
    regionLanguage: (unit: Unit) =>
      [unit.regions.join(", "), unit.languages.join(", ")].filter(Boolean).join(" / "),
    /** "Manual" says more than "Extra"; an extra of no particular kind stays "Extra". */
    role: (unit: Unit) =>
      unit.role === "extra" && unit.extra_kind && unit.extra_kind !== "other"
        ? t(`extra_${unit.extra_kind}`)
        : t(`role_${unit.role}`),
  };
}

export const DUMP_MARKS = {
  good: "available",
  bad: "incomplete",
  partial: "incomplete",
  damaged: "failed",
  unknown: undefined,
  unsupported: undefined,
  open: undefined,
} as const;

function DumpNote({ dump }: { dump: Dump }) {
  const { t } = useI18n();
  return (
    <Note mark={DUMP_MARKS[dump]} title={t(`dumpHint_${dump}`)}>
      {t(`dump_${dump}`)}
    </Note>
  );
}

export function UnitNotes({ unit }: { unit: Unit }) {
  const { t } = useI18n();
  const labels = [
    ...unit.review.map((reason) => t(`review_${reason}`)),
    ...unit.issues.map((issue) => t(`issue_${issue}`)),
  ];
  return (
    <>
      {labels.map((label) => (
        <Note key={label} mark="incomplete">
          {label}
        </Note>
      ))}
      {unit.dump && unit.dump !== "unsupported" && <DumpNote dump={unit.dump} />}
      {unit.outdated && <Note title={t("outdatedHint")}>{t("outdated")}</Note>}
      {unit.keep && <Note title={t("keepHint")}>{t("kept")}</Note>}
      {unit.missing && <Note mark="failed">{t("missing")}</Note>}
    </>
  );
}

export function DetailModal({ id, onClose }: { id: number; onClose: () => void }) {
  const { t, formatBytes } = useI18n();
  const texts = useUnitTexts();
  const query = useQuery({
    queryKey: ["units", "detail", id],
    queryFn: () => api.get<UnitDetail>(`/units/${id}`),
  });

  return (
    <Modal opened onClose={onClose} size="xl" title={query.data?.game_title ?? t("details")}>
      <QueryView query={query}>
        {(unit) => {
          const rows = [
            [t("ownTitle"), unit.title === unit.game_title ? null : unit.title],
            [t("platform"), texts.platform(unit)],
            [t("role"), texts.role(unit)],
            [t("kind"), t(`kind_${unit.kind}`)],
            [t("version"), texts.version(unit)],
            [t("edition"), unit.edition],
            [t("year"), unit.year],
            [t("regionLanguage"), texts.regionLanguage(unit)],
            [t("externalId"), unit.external_id],
            [t("dumpName"), unit.dump_names.join(", ")],
            [t("otherTags"), unit.tags.join(", ")],
          ].filter(([, value]) => value);
          return (
            <Stack>
              <Group gap="4px 12px">
                <UnitNotes unit={unit} />
              </Group>
              <Table variant="vertical">
                <Table.Tbody>
                  {rows.map(([label, value]) => (
                    <Table.Tr key={label}>
                      <Table.Th scope="row" w={200}>{label}</Table.Th>
                      <Table.Td>{value}</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
              <Title order={3} size="h5">
                {t("files")}{" "}
                <Text span inherit c="dimmed" className="tabular">
                  {unit.files.length}
                </Text>
              </Title>
              <Table>
                <Table.Tbody>
                  {unit.files.map((file) => (
                    <Table.Tr key={file.path}>
                      <Table.Td className="path">{file.path}</Table.Td>
                      <Table.Td ta="right" className="tabular" style={{ whiteSpace: "nowrap" }}>
                        {formatBytes(file.size)}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Stack>
          );
        }}
      </QueryView>
    </Modal>
  );
}

/** Correct what decides about versions, for a unit that is in the library. */
export function VersionModal(props: { unit: Unit; onClose: () => void; onSaved: () => void }) {
  const { t } = useI18n();
  const { unit } = props;
  const [role, setRole] = useState(unit.role);
  const [extraKind, setExtraKind] = useState<ExtraKind>(unit.extra_kind ?? "other");
  const [version, setVersion] = useState(unit.version ?? "");
  const [fromVersion, setFromVersion] = useState(unit.from_version ?? "");
  const [keep, setKeep] = useState(unit.keep);
  const save = useMutation({
    mutationFn: () =>
      api.patch(`/units/${unit.id}`, {
        role,
        ...(role === "extra" && { extra_kind: extraKind }),
        version: version.trim() || null,
        from_version: (role === "patch" && fromVersion.trim()) || null,
        keep,
      }),
    onSuccess: props.onSaved,
  });

  return (
    <Modal opened onClose={props.onClose} title={t("editVersion")}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Stack>
          <Text className="path">
            {unit.path}
          </Text>
          <TextInput
            label={t("version")}
            data-autofocus
            maxLength={64}
            value={version}
            onChange={(event) => setVersion(event.currentTarget.value)}
          />
          <Select
            label={t("role")}
            allowDeselect={false}
            data={ROLES.map((value) => ({ value, label: t(`role_${value}`) }))}
            value={role}
            onChange={(value) => value && setRole(value as Unit["role"])}
          />
          {role === "extra" && (
            <Select
              label={t("extraKind")}
              allowDeselect={false}
              data={EXTRA_KINDS.map((value) => ({ value, label: t(`extra_${value}`) }))}
              value={extraKind}
              onChange={(value) => value && setExtraKind(value as ExtraKind)}
            />
          )}
          {role === "patch" && (
            <TextInput
              label={t("fromVersion")}
              description={t("fromVersionHint")}
              maxLength={64}
              value={fromVersion}
              onChange={(event) => setFromVersion(event.currentTarget.value)}
            />
          )}
          <Checkbox
            label={t("keep")}
            description={t("keepHint")}
            checked={keep}
            onChange={(event) => setKeep(event.currentTarget.checked)}
          />
          <ErrorAlert error={save.error} />
          <Group justify="flex-end">
            <Button variant="default" onClick={props.onClose}>
              {t("cancel")}
            </Button>
            <Button type="submit" loading={save.isPending}>
              {t("save")}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

/**
 * Edit one or many units. `known` are the selected units the page has loaded; with a
 * selection across pages that may not be all of them, so nothing is shown as common then.
 */
export function EditModal(props: {
  selection: Selection;
  count: number;
  known: Unit[];
  onClose: () => void;
  onSaved: (changes: UnitChanges) => void;
}) {
  const { t, formatNumber } = useI18n();
  const platforms = usePlatforms();
  const [changes, setChanges] = useState<UnitChanges>({});
  const patch = (change: UnitChanges) => setChanges((old) => ({ ...old, ...change }));
  const many = props.count > 1;
  const complete = props.known.length === props.count;

  function common<K extends keyof UnitChanges & keyof Unit>(field: K): Unit[K] | undefined {
    if (!complete) return undefined;
    const [first, ...rest] = props.known.map((unit) => unit[field]);
    const same = rest.every((value) => JSON.stringify(value) === JSON.stringify(first));
    return same ? (first as Unit[K]) : undefined;
  }
  function field<K extends keyof UnitChanges & keyof Unit>(name: K) {
    const shared = common(name);
    const touched = name in changes;
    return {
      value: touched ? changes[name] : shared,
      placeholder: !touched && shared === undefined ? t("mixed") : undefined,
    };
  }

  const title = field("game_title");
  const platform = field("platform_id");
  const role = field("role");
  const extraKind = field("extra_kind");
  const version = field("version");
  const fromVersion = field("from_version");
  const edition = field("edition");
  const year = field("year");
  const regions = field("regions");
  const languages = field("languages");

  const [search] = useDebouncedValue((changes.game_title ?? "").trim(), 200);
  const suggestions = useQuery({
    queryKey: ["game-titles", search],
    queryFn: () => api.get<string[]>(`/games/titles?search=${encodeURIComponent(search)}`),
    enabled: search !== "",
  });

  const save = useMutation({
    mutationFn: () => api.post("/units/edit", { selection: props.selection, changes }),
    onSuccess: () => props.onSaved(changes),
  });
  // An empty text field means "none", which the server expects as null.
  const orNull = (text: string) => (text.trim() === "" ? null : text);

  return (
    <Modal
      opened
      onClose={props.onClose}
      size="lg"
      title={many ? t("editCount", { count: formatNumber(props.count) }) : t("editEntry")}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (Object.keys(changes).length === 0) props.onClose();
          else save.mutate();
        }}
      >
        <Stack>
          <Text size="sm" c="dimmed">
            {many && `${t("editManyHint")} `}
            {t("editHint")}
          </Text>
          {!many && props.known[0] && (
            <Text className="path">
              {props.known[0].path}
            </Text>
          )}
          <Autocomplete
            label={t("game")}
            data-autofocus
            maxLength={512}
            required={!many || "game_title" in changes}
            data={suggestions.data ?? []}
            filter={({ options }) => options}
            value={title.value ?? ""}
            placeholder={title.placeholder}
            onChange={(game_title) => patch({ game_title })}
          />
          <Group grow align="flex-start">
            <Select
              label={t("platform")}
              searchable
              allowDeselect={false}
              data={platforms.data?.map((p) => ({ value: String(p.id), label: p.name })) ?? []}
              value={platform.value == null ? null : String(platform.value)}
              placeholder={platform.placeholder ?? t("noPlatform")}
              onChange={(value) => value && patch({ platform_id: Number(value) })}
            />
            <Select
              label={t("role")}
              allowDeselect={false}
              data={ROLES.map((value) => ({ value, label: t(`role_${value}`) }))}
              value={role.value ?? null}
              placeholder={role.placeholder}
              onChange={(value) => value && patch({ role: value as Unit["role"] })}
            />
          </Group>
          {role.value === "extra" && (
            <Select
              label={t("extraKind")}
              allowDeselect={false}
              data={EXTRA_KINDS.map((value) => ({ value, label: t(`extra_${value}`) }))}
              value={extraKind.value ?? null}
              placeholder={extraKind.placeholder ?? t("extra_other")}
              onChange={(value) => value && patch({ extra_kind: value as ExtraKind })}
            />
          )}
          <Group grow align="flex-start">
            <TextInput
              label={t("version")}
              maxLength={64}
              value={version.value ?? ""}
              placeholder={version.placeholder}
              onChange={(event) => patch({ version: orNull(event.currentTarget.value) })}
            />
            <NumberInput
              label={t("year")}
              min={1950}
              max={2100}
              allowDecimal={false}
              hideControls
              value={year.value ?? ""}
              placeholder={year.placeholder}
              onChange={(value) => patch({ year: value === "" ? null : Number(value) })}
            />
          </Group>
          {role.value === "patch" && (
            <TextInput
              label={t("fromVersion")}
              description={t("fromVersionHint")}
              maxLength={64}
              value={fromVersion.value ?? ""}
              placeholder={fromVersion.placeholder}
              onChange={(event) => patch({ from_version: orNull(event.currentTarget.value) })}
            />
          )}
          <TextInput
            label={t("edition")}
            description={t("editionHint")}
            maxLength={64}
            value={edition.value ?? ""}
            placeholder={edition.placeholder}
            onChange={(event) => patch({ edition: orNull(event.currentTarget.value) })}
          />
          <Group grow align="flex-start">
            <TagsInput
              label={t("regions")}
              description={t("extensionsHint")}
              value={regions.value ?? []}
              placeholder={regions.placeholder}
              onChange={(value) => patch({ regions: value })}
            />
            <TagsInput
              label={t("languages")}
              description={t("extensionsHint")}
              value={languages.value ?? []}
              placeholder={languages.placeholder}
              onChange={(value) => patch({ languages: value })}
            />
          </Group>
          <ErrorAlert error={save.error} />
          <Group justify="flex-end">
            <Button variant="default" onClick={props.onClose}>
              {t("cancel")}
            </Button>
            <Button type="submit" loading={save.isPending}>
              {t("save")}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
