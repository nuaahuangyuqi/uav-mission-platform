import Form, { getDefaultRegistry } from '@rjsf/core';
import { useMemo } from 'react';
import { customizeValidator } from '@rjsf/validator-ajv8';
import { TranslatableString as Text } from '@rjsf/utils';
import type { FieldProps, IconButtonProps, RJSFSchema, RJSFValidationError } from '@rjsf/utils';
import type { Config, Plugin, PointENU } from '../types';
import { readableMessage } from '../utils/labels';

const validator = customizeValidator<Config>();

const strings: Record<Text, string> = {
  [Text.ArrayItemTitle]: '项目', [Text.MissingItems]: '缺少列表项定义',
  [Text.YesLabel]: '是', [Text.NoLabel]: '否', [Text.CloseLabel]: '关闭', [Text.ErrorsLabel]: '表单错误',
  [Text.NewStringDefault]: '新值', [Text.AddButton]: '添加', [Text.AddItemButton]: '添加一项',
  [Text.CopyButton]: '复制', [Text.MoveDownButton]: '下移', [Text.MoveUpButton]: '上移', [Text.RemoveButton]: '删除',
  [Text.NowLabel]: '现在', [Text.ClearLabel]: '清空', [Text.AriaDateLabel]: '选择日期', [Text.PreviewLabel]: '预览',
  [Text.DecrementAriaLabel]: '数值减一', [Text.IncrementAriaLabel]: '数值加一',
  [Text.UnknownFieldType]: '未知字段类型：%1', [Text.OptionPrefix]: '选项 %1',
  [Text.TitleOptionPrefix]: '%1 · 选项 %2', [Text.KeyLabel]: '%1 的名称',
  [Text.InvalidObjectField]: '“%1”的对象配置无效：%2。',
  [Text.UnsupportedField]: '此字段格式暂不支持。',
  [Text.UnsupportedFieldWithId]: '暂不支持字段“%1”的格式。',
  [Text.UnsupportedFieldWithReason]: '此字段格式暂不支持：%1。',
  [Text.UnsupportedFieldWithIdAndReason]: '暂不支持字段“%1”的格式：%2。',
  [Text.FilesInfo]: '**%1**（%2，%3 字节）',
};

function translate(key: Text, params: string[] = []): string {
  return (strings[key] ?? key).replace(/%(\d+)/g, (token, index) => params[Number(index) - 1] ?? token).trim();
}

function formButton(key: Text, action: string) {
  return function FormButton({ registry, className, onClick, disabled, style }: IconButtonProps<Config>) {
    const label = registry.translateString(key);
    return <button onClick={onClick} disabled={disabled} style={style} type="button" className={`form-action ${action}${className ? ` ${className}` : ''}`} title={label}>{label}</button>;
  };
}

const templates = { ButtonTemplates: {
  AddButton: formButton(Text.AddItemButton, 'form-add'), CopyButton: formButton(Text.CopyButton, 'form-copy'),
  MoveUpButton: formButton(Text.MoveUpButton, 'form-up'), MoveDownButton: formButton(Text.MoveDownButton, 'form-down'),
  RemoveButton: formButton(Text.RemoveButton, 'form-remove'),
} };

function translateErrors(errors: RJSFValidationError[]): RJSFValidationError[] {
  return errors.map(error => {
    const message = readableMessage(error.message ?? '', error.name);
    return { ...error, message, stack: message };
  });
}

export type GeometryField = { name: string; label: string; minItems: number; shape: 'polygon' | 'points' | 'point' };
const isEnuSchema = (schema: RJSFSchema) => ['x', 'y', 'z'].every(axis => schema.properties?.[axis]);

export type PickMapPoint = (label: string, apply: (point: PointENU) => void) => void;
type PointFormContext = { pickMapPoint?: PickMapPoint };
const DefaultObjectField = getDefaultRegistry<Config, RJSFSchema, PointFormContext>().fields.ObjectField;

function MapPointField(props: FieldProps<Config, RJSFSchema, PointFormContext>) {
  const { schema, readonly, disabled, formContext, formData, onChange } = props;
  const pick = formContext?.pickMapPoint;
  const label = schema.title ?? '位置';
  return <>
    {pick && !readonly && isEnuSchema(schema) && <button className="schema-map-point" type="button" disabled={disabled}
      aria-label={'在地图上选择' + label} onClick={() => pick(label, ({ x, y, z }) => {
        // 由当前 RJSF 字段回填，数组中的其他目标以及本项手填高度、航向保持原值。
        onChange({ ...formData, x, y, z: typeof formData?.z === 'number' ? formData.z : z });
      })}>在地图上选点</button>}
    <DefaultObjectField {...props} />
  </>;
}
const pointFields = { ObjectField: MapPointField };

function resolve(schema: RJSFSchema, root: RJSFSchema): RJSFSchema {
  const ref = schema.$ref;
  if (!ref?.startsWith('#/')) return schema;
  let value: unknown = root;
  for (const part of ref.slice(2).split('/')) {
    if (!value || typeof value !== 'object') return schema;
    value = (value as Record<string, unknown>)[part.replace(/~1/g, '/').replace(/~0/g, '~')];
  }
  return value && typeof value === 'object' ? value as RJSFSchema : schema;
}

export function geometryFields(root: RJSFSchema): GeometryField[] {
  return Object.entries(root.properties ?? {}).flatMap<GeometryField>(([name, field]) => {
    if (!field || typeof field !== 'object') return [];
    const property = field as RJSFSchema;
    const resolved = resolve(property, root);
    const { type, items, title, minItems = 0 } = resolved;
    const label = property.title ?? title ?? name;
    if (isEnuSchema(resolved)) return [{ name, label, minItems: 1, shape: 'point' }];
    if (type !== 'array' || !items || typeof items !== 'object' || Array.isArray(items)) return [];
    const item = resolve(items, root);
    // Pydantic 的 ENU 点使用 x/y/z，围栏和区域使用两个数字组成的数组。
    if (isEnuSchema(item)) {
      return [{ name, label, minItems, shape: 'points' }];
    }
    if (item.type === 'array' && (item.minItems === 2 || item.maxItems === 2)) {
      return [{ name, label, minItems, shape: 'polygon' }];
    }
    return [];
  });
}

export function schemaFieldTitles(root: RJSFSchema): Record<string, string> {
  const titles: Record<string, string> = {};

  function collect(schema: RJSFSchema) {
    for (const [name, property] of Object.entries(schema.properties ?? {})) {
      if (typeof property !== 'object') continue;
      const { title } = property as RJSFSchema;
      if (typeof title === 'string') titles[name] = title;
    }
  }

  collect(root);
  for (const definition of Object.values(root.$defs ?? root.definitions ?? {})) {
    if (typeof definition === 'object') collect(definition);
  }
  return titles;
}

function adaptSchema(schema: RJSFSchema): RJSFSchema {
  // RJSF v5 使用草案 7 的元组语法，Pydantic v2 会输出 prefixItems。
  const translated = JSON.parse(JSON.stringify(schema), (_, value) => {
    if (value && typeof value === 'object' && Array.isArray(value.prefixItems)) {
      const { prefixItems, ...rest } = value;
      return { ...rest, items: prefixItems, additionalItems: false };
    }
    return value;
  });
  return translated;
}

export default function SchemaForm({ plugin, value, onChange, idPrefix, pickMapPoint, populateDefaults = true }: {
  plugin: Plugin; value: Config; onChange: (value: Config) => void; idPrefix: string; pickMapPoint?: PickMapPoint;
  populateDefaults?: boolean;
}) {
  const schema = useMemo(() => adaptSchema(plugin.config_json_schema), [plugin.config_json_schema]);
  return <Form<Config, RJSFSchema, PointFormContext> key={plugin.id} schema={schema} validator={validator} idPrefix={idPrefix}
    fields={pickMapPoint && pointFields} formContext={{ pickMapPoint }}
    templates={templates} translateString={translate} transformErrors={translateErrors} liveValidate onSubmit={() => {}}
    formData={value} onChange={event => onChange(event.formData ?? {})}
    experimental_defaultFormStateBehavior={populateDefaults ? undefined : { emptyObjectFields: 'skipDefaults' }}
    uiSchema={{ 'ui:submitButtonOptions': { norender: true } }}
    showErrorList={false} noHtml5Validate />;
}
