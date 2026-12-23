import {
  Autocomplete, Button, Group, Modal, MultiSelect, NumberInput, Stack, Text, VisuallyHidden,
} from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type GameListItem, type ReleaseStatus } from "../api";
import { ErrorAlert } from "../components";
import { useI18n } from "../i18n";
import { usePlatforms } from "./PlatformsPage";

export const STATUSES: ReleaseStatus[] = ["available", "incomplete", "wanted"];

export function StatusLabel({ status }: { status: ReleaseStatus }) {
  const { t } = useI18n();
  return (
    <span className="status">
      <span className="status-mark" data-status={status} />
      <span className="status-word" data-status={status}>
        {t(`rel_${status}`)}
      </span>
    </span>
  );
}

/** One line per platform, showing the best status among its releases. */
export function PlatformStatuses({ releases }: { releases: GameListItem["releases"] }) {
  const { t } = useI18n();
  const platforms = usePlatforms();
  const best = new Map<number, ReleaseStatus>();
  for (const { platform_id, status } of releases) {
    const current = best.get(platform_id);
    if (!current || STATUSES.indexOf(status) < STATUSES.indexOf(current))
      best.set(platform_id, status);
  }
  return (
    <Stack gap={4}>
      {[...best].map(([id, status]) => (
        <span key={id} className="status">
          <span className="status-mark" data-status={status} />
          <span>
            {platforms.data?.find((p) => p.id === id)?.name}{" "}
            {status === "available" ? (
              <VisuallyHidden>{t("rel_available")}</VisuallyHidden>
            ) : (
              <span className="status-word" data-status={status}>
                {t(`rel_${status}`)}
              </span>
            )}
          </span>
        </span>
      ))}
    </Stack>
  );
}

/** The cover, or a plain case labelled with title and platform while there is none. */
export function Cover(props: { file: string | null; title: string; platformId?: number }) {
  const platforms = usePlatforms();
  if (props.file)
    return (
      <div className="cover">
        <img src={`/api/v1/covers/${props.file}`} alt="" loading="lazy" />
      </div>
    );
  return (
    <div className="cover case" aria-hidden>
      <Text className="case-title" lineClamp={5}>
        {props.title}
      </Text>
      <span className="case-platform">
        {platforms.data?.find((p) => p.id === props.platformId)?.name}
      </span>
    </div>
  );
}

export function TitleInput(props: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const [search] = useDebouncedValue(props.value.trim(), 200);
  const suggestions = useQuery({
    queryKey: ["game-titles", search],
    queryFn: () => api.get<string[]>(`/games/titles?search=${encodeURIComponent(search)}`),
    enabled: search !== "",
  });
  return (
    <Autocomplete
      {...props}
      data-autofocus
      required
      maxLength={512}
      data={suggestions.data ?? []}
      filter={({ options }) => options}
    />
  );
}

export function AddGameModal({ onClose }: { onClose: () => void }) {
  const { t } = useI18n();
  const platforms = usePlatforms();
  const queryClient = useQueryClient();
  const [title, setTitle] = useState("");
  const [year, setYear] = useState<number | null>(null);
  const [platformIds, setPlatformIds] = useState<string[]>([]);
  const add = useMutation({
    mutationFn: () =>
      api.post<{ id: number; added: number }>("/games", {
        title,
        year,
        platform_ids: platformIds.map(Number),
      }),
    onSuccess: ({ added }) => {
      if (added > 0) onClose();
      queryClient.invalidateQueries({ queryKey: ["units"] });
      return queryClient.invalidateQueries({ queryKey: ["games"] });
    },
  });

  return (
    <Modal opened onClose={onClose} title={t("addGame")}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          add.mutate();
        }}
      >
        <Stack>
          <Text size="sm" c="dimmed">
            {t("addGameHint")}
          </Text>
          <TitleInput label={t("title")} value={title} onChange={setTitle} />
          <YearInput value={year} onChange={setYear} />
          <MultiSelect
            label={t("wantedFor")}
            withAsterisk
            searchable
            data={platforms.data?.map((p) => ({ value: String(p.id), label: p.name })) ?? []}
            value={platformIds}
            onChange={setPlatformIds}
          />
          <ErrorAlert error={add.error} />
          {add.data?.added === 0 && <Text size="sm">{t("nothingAdded")}</Text>}
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              {t("cancel")}
            </Button>
            <Button type="submit" loading={add.isPending} disabled={platformIds.length === 0}>
              {t("add")}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

export function YearInput(props: {
  value: number | null;
  onChange: (value: number | null) => void;
}) {
  const { t } = useI18n();
  return (
    <NumberInput
      label={t("year")}
      min={1950}
      max={2100}
      allowDecimal={false}
      hideControls
      value={props.value ?? ""}
      onChange={(value) => props.onChange(value === "" ? null : Number(value))}
    />
  );
}
