import { callService, type Connection } from "home-assistant-js-websocket";
import { beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import {
  createSchedule,
  SCHEDULES_CALENDAR,
  type CreateScheduleInput,
} from "../src/schedules/api.js";

vi.mock("home-assistant-js-websocket", () => ({
  callService: vi.fn(),
  getUser: vi.fn(),
}));

const INPUT: CreateScheduleInput = {
  targetEntityId: "switch.heater_1",
  targetName: "Heater 1",
  startIso: "2026-08-12T19:30:00.000Z",
  username: "Jon",
  userId: "ha-user-abc123",
  nNumber: "N628FN",
  aircraftType: "C182",
};

/**
 * A connection answering `auth_oidc/user_claims` with `claims`. Each call builds
 * a new object, so the per-connection claims cache never leaks between tests.
 * The mock is returned alongside so assertions don't reach back through the
 * connection for it.
 */
function connectionWithClaims(claims: Record<string, unknown>): {
  connection: Connection;
  asked: Mock;
} {
  const asked = vi.fn(() => Promise.resolve({ claims }));
  return {
    connection: { sendMessagePromise: asked } as unknown as Connection,
    asked,
  };
}

/** A connection whose claims lookup rejects (auth_oidc absent, socket hiccup). */
function connectionWithoutClaimsSupport(): Connection {
  return {
    sendMessagePromise: vi.fn(() =>
      Promise.reject(new Error("unknown_command")),
    ),
  } as unknown as Connection;
}

/** The payload written into the created event's description. */
function createdPayload(): Record<string, unknown> {
  const data = vi.mocked(callService).mock.calls[0]?.[3] as {
    description: string;
  };
  return JSON.parse(data.description) as Record<string, unknown>;
}

beforeEach(() => {
  vi.mocked(callService).mockReset();
  vi.mocked(callService).mockResolvedValue(undefined);
});

describe("createSchedule", () => {
  it("writes the signed-in user's email and sub into the payload", async () => {
    const { connection, asked } = connectionWithClaims({
      email: "jon@example.com",
      sub: "133096",
    });

    await createSchedule(connection, INPUT);

    expect(asked).toHaveBeenCalledWith({ type: "auth_oidc/user_claims" });
    expect(createdPayload()).toMatchObject({
      entity_id: "switch.heater_1",
      source: "local",
      username: "Jon",
      user_id: "ha-user-abc123",
      user_email: "jon@example.com",
      user_sub: "133096",
      n_number: "N628FN",
      aircraft_type: "C182",
    });
  });

  it("creates the event on the local schedules calendar", async () => {
    const { connection } = connectionWithClaims({});

    await createSchedule(connection, INPUT);

    const [, domain, service, data, target] =
      vi.mocked(callService).mock.calls[0]!;
    expect([domain, service]).toEqual(["calendar", "create_event"]);
    expect(target).toEqual({ entity_id: SCHEDULES_CALENDAR });
    expect(data).toMatchObject({
      summary: "Jon - N628FN",
      start_date_time: INPUT.startIso,
      end_date_time: "2026-08-12T19:31:00.000Z",
    });
  });

  it("leaves both null for a user who signed in with Home Assistant", async () => {
    // Non-OIDC users have no captured claims, so the command answers with none.
    const { connection } = connectionWithClaims({});

    await createSchedule(connection, INPUT);

    expect(createdPayload()).toMatchObject({
      user_email: null,
      user_sub: null,
      username: "Jon",
    });
  });

  it("still creates the schedule when the claims lookup fails", async () => {
    // Scheduling a heater matters more than recording who asked for it.
    const connection = connectionWithoutClaimsSupport();

    await expect(createSchedule(connection, INPUT)).resolves.toBeUndefined();
    expect(createdPayload()).toMatchObject({
      user_email: null,
      user_sub: null,
    });
  });

  it("ignores claim values that are not usable strings", async () => {
    const { connection } = connectionWithClaims({ email: "", sub: 133096 });

    await createSchedule(connection, INPUT);

    expect(createdPayload()).toMatchObject({
      user_email: null,
      user_sub: null,
    });
  });

  it("asks for the claims once per connection", async () => {
    const { connection, asked } = connectionWithClaims({
      email: "jon@example.com",
      sub: "133096",
    });

    await createSchedule(connection, INPUT);
    await createSchedule(connection, INPUT);

    expect(asked).toHaveBeenCalledTimes(1);
    expect(createdPayload()).toMatchObject({ user_email: "jon@example.com" });
  });
});
