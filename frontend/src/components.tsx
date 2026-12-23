import {
  Alert, Button, Center, Group, Loader, Modal, Stack, Table, Text, TextInput, Title,
} from "@mantine/core";
import type { UseQueryResult } from "@tanstack/react-query";
import { Search } from "lucide-react";
import type { ReactNode } from "react";
import { useI18n } from "./i18n";

export function ErrorAlert({ error }: { error: unknown }) {
  const { errorText } = useI18n();
  return error ? (
    <Alert color="red" role="alert">
      {errorText(error)}
    </Alert>
  ) : null;
}

export function QueryView<T>({
  query,
  children,
}: {
  query: UseQueryResult<T>;
  children: (data: T) => ReactNode;
}) {
  const { t } = useI18n();
  if (query.data !== undefined) return children(query.data);
  if (query.isError)
    return (
      <Stack align="flex-start">
        <ErrorAlert error={query.error} />
        <Button variant="default" onClick={() => query.refetch()}>
          {t("retry")}
        </Button>
      </Stack>
    );
  return (
    <Center p="xl">
      <Loader />
    </Center>
  );
}

export function ConfirmModal(props: {
  title: string;
  text: string;
  /** The button's text, "Remove" by default. */
  confirm?: string;
  /** Nothing is lost by it, so do not warn in red. */
  harmless?: boolean;
  error: unknown;
  loading: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const { t } = useI18n();
  return (
    <Modal opened onClose={props.onClose} title={props.title}>
      <Stack>
        <Text>{props.text}</Text>
        <ErrorAlert error={props.error} />
        <Group justify="flex-end">
          <Button variant="default" onClick={props.onClose}>
            {t("cancel")}
          </Button>
          <Button
            color={props.harmless ? undefined : "red"}
            loading={props.loading}
            onClick={props.onConfirm}
          >
            {props.confirm ?? t("remove")}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

export function PageHeader(props: { title: string; count?: string; children?: ReactNode }) {
  return (
    <Group justify="space-between" gap="8px 16px" mih={36}>
      <Group gap="0 12px" align="baseline">
        <Title order={2}>{props.title}</Title>
        {props.count && (
          <Text size="sm" c="dimmed" className="tabular">
            {props.count}
          </Text>
        )}
      </Group>
      {props.children && (
        <Group gap={8} justify="flex-end">
          {props.children}
        </Group>
      )}
    </Group>
  );
}

export function SearchInput(props: { value: string; onChange: (value: string) => void }) {
  const { t } = useI18n();
  return (
    <TextInput
      className="toolbar-search"
      type="search"
      aria-label={t("search")}
      placeholder={t("search")}
      leftSection={<Search size={16} strokeWidth={1.5} aria-hidden />}
      value={props.value}
      onChange={(event) => props.onChange(event.currentTarget.value)}
    />
  );
}

/**
 * A table that turns into stacked blocks on a phone. There the header is gone, so cells
 * that need a name carry it as `data-label`; row buttons go in a cell `list-actions`.
 */
export function ListTable(props: {
  minWidth: number;
  selectable?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="list-scroll">
      <Table
        className="list"
        highlightOnHover
        data-selectable={props.selectable || undefined}
        __vars={{ "--list-min-width": `${props.minWidth}px` }}
      >
        {props.children}
      </Table>
    </div>
  );
}

type Mark = "available" | "incomplete" | "wanted" | "failed";

/** A short remark in a row. With a mark it says something about the state, without it is an aside. */
export function Note(props: { mark?: Mark; title?: string; children: ReactNode }) {
  return (
    <span className="status" title={props.title}>
      {props.mark && <span className="status-mark" data-status={props.mark} />}
      <span className="status-word" data-status={props.mark}>
        {props.children}
      </span>
    </span>
  );
}
