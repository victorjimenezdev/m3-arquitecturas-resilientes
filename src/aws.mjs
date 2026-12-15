import { DynamoDBClient, GetItemCommand, PutItemCommand } from "@aws-sdk/client-dynamodb";
import { LambdaClient, InvokeCommand } from "@aws-sdk/client-lambda";
import { gateway } from "./gateway.mjs";
import { initial } from "./health.mjs";

const db = new DynamoDBClient({ maxAttempts: 1 });
const lambda = new LambdaClient({ maxAttempts: 1 });
const TableName = process.env.TABLE;
const Key = { id: { S: "health" } };

const store = {
  async read() {
    const { Item } = await db.send(new GetItemCommand({ TableName, Key, ConsistentRead: true }));
    return Item ? JSON.parse(Item.state.S) : initial;
  },
  async save(version, next) {
    try {
      await db.send(new PutItemCommand({
        TableName,
        Item: { ...Key, revision: { N: String(next.version) }, state: { S: JSON.stringify(next) } },
        ConditionExpression: version ? "revision = :old" : "attribute_not_exists(id)",
        ...(version && { ExpressionAttributeValues: { ":old": { N: String(version) } } }),
      }));
      return true;
    } catch (error) {
      if (error.name === "ConditionalCheckFailedException") return false;
      throw error;
    }
  },
};

async function invoke(level, input) {
  const result = await lambda.send(new InvokeCommand({
    FunctionName: process.env["LEVEL_" + level],
    InvocationType: "RequestResponse",
    Payload: Buffer.from(JSON.stringify(input)),
  }));
  if (result.FunctionError) throw new Error("Level invocation failed");
  return JSON.parse(Buffer.from(result.Payload).toString("utf8"));
}

export const handler = gateway(store, invoke);
