// 从契约生成的类型（generated/openapi.d.ts，npm run gen:api）到前端 API 层的桥。
// 类型只来自契约，运行时没有任何内容：这个文件编译后是空的。
import type { components, operations } from "./generated/openapi";

/** 契约里的 schema，例如 Schemas["TradeRecord"] */
export type Schemas = components["schemas"];

/** 契约里的操作，key 是 operationId，例如 Operations["handleMarketOrder"] */
export type Operations = operations;

/**
 * 把指定的字段改成必填。
 *
 * 契约现在没有标 required（springdoc 不会从非空约束推出来），所有响应字段都是可选的。
 * 前端实际依赖的字段在这里重新断言一次；后端把这些字段标成 required 之后，这里的包装可以去掉。
 */
export type RequireKeys<T, K extends keyof T> = Omit<T, K> &
  Required<Pick<T, K>>;

/**
 * 操作的 200 响应体，例如 OkBody<Operations["handleMarketOrder"]>。
 * 200 声明了多种 content type 时，结果是它们的联合类型。
 */
export type OkBody<Op> = Op extends {
  responses: { 200: { content: infer C } };
}
  ? C[keyof C]
  : never;

/** 操作的查询参数 */
export type QueryOf<Op> = Op extends { parameters: { query?: infer Q } }
  ? NonNullable<Q>
  : never;
