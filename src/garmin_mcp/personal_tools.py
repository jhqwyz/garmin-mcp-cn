"""Tools supported by the official Personal API, with original response fields."""
from datetime import date as calendar_date
import asyncio
from functools import partial, wraps
import json

from mcp.types import ToolAnnotations

from garmin_mcp.personal_api import PROFILE_PATH


def valid_date(value: str) -> str:
    try:
        if calendar_date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError:
        raise ValueError("Dates must be real YYYY-MM-DD calendar dates") from None
    return value


def valid_range(start: str, end: str, max_days: int = 366):
    days = (calendar_date.fromisoformat(valid_date(end)) - calendar_date.fromisoformat(valid_date(start))).days + 1
    if not 1 <= days <= max_days:
        raise ValueError(f"Date range must contain 1 to {max_days} inclusive days")


def register_tools(app, client):
    def tool():
        def register(function):
            @wraps(function)
            async def invoke(*args, **kwargs):
                return await asyncio.to_thread(partial(function, *args, **kwargs))
            return app.tool(structured_output=False, annotations=ToolAnnotations(
                readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True,
            ))(invoke)
        return register

    def read(path, **params):
        return json.dumps(client.get(path, params or None), ensure_ascii=False)

    # Explicit offload: this MCP SDK executes ordinary sync tools on its event loop.
    @tool()
    def get_userprofile_settings() -> str:
        """Read profile settings through Garmin Personal API."""
        return read(PROFILE_PATH)

    @tool()
    def get_stats(date: str) -> str:
        """Read daily health/activity summary. Returns the original V2 data envelope."""
        return read("/usersummary-service/v2/dailysummaries", startDate=valid_date(date), endDate=date)

    @tool()
    def get_sleep_data(date: str) -> str:
        """Read full daily sleep data, preserving nulls, stages and GMT timestamps."""
        return read("/sleep-service/sleep/dailySleep", date=valid_date(date))

    @tool()
    def get_sleep_summary(date: str) -> str:
        """Read Garmin's native sleep summary for one day, retaining original fields."""
        return read("/sleep-service/sleep/dailySleepSummariesByDate", startDate=valid_date(date), endDate=date)

    @tool()
    def get_heart_rates(date: str) -> str:
        """Read daily heart rate metrics and available time series."""
        return read("/wellness-service/wellness/dailyHeartRate", date=valid_date(date))

    @tool()
    def get_hrv_data(date: str) -> str:
        """Read daily HRV summary and available readings."""
        return read(f"/hrv-service/hrv/{valid_date(date)}")

    @tool()
    def get_spo2_data(date: str) -> str:
        """Read daily blood oxygen and acclimation data; missing data stays null."""
        return read(f"/wellness-service/wellness/daily/spo2acclimation/{valid_date(date)}")

    @tool()
    def get_fitnessage_data(date: str) -> str:
        """Read Garmin's fitness age estimate for the requested day."""
        return read(f"/fitnessage-service/fitnessage/v2/{valid_date(date)}")

    @tool()
    def get_hydration_data(date: str) -> str:
        """Read hydration statistics for one day."""
        day = valid_date(date)
        return read(f"/usersummary-service/stats/hydration/daily/{day}/{day}")

    @tool()
    def get_daily_steps(start_date: str, end_date: str) -> str:
        """Read daily steps for an inclusive date range, at most 28 days."""
        valid_range(start_date, end_date, 28)
        return read(f"/usersummary-service/stats/steps/daily/{start_date}/{end_date}")

    @tool()
    def get_daily_stress(start_date: str, end_date: str) -> str:
        """Read daily stress statistics (not the full curve), at most 28 inclusive days."""
        valid_range(start_date, end_date, 28)
        return read(f"/usersummary-service/stats/stress/daily/{start_date}/{end_date}")

    @tool()
    def get_body_battery(start_date: str, end_date: str) -> str:
        """Read daily Body Battery reports and available time series, at most 31 days."""
        valid_range(start_date, end_date, 31)
        return read("/wellness-service/wellness/bodyBattery/reports/daily", startDate=start_date, endDate=end_date)

    @tool()
    def get_body_composition(start_date: str, end_date: str | None = None) -> str:
        """Read all weight/body composition measurements in an inclusive range (max 366 days)."""
        end_date = end_date or start_date
        valid_range(start_date, end_date)
        return read(f"/weight-service/weight/range/{start_date}/{end_date}", includeAll="true")

    @tool()
    def get_activities(start: int = 0, limit: int = 20) -> str:
        """Read one page of activities. start is a nonnegative offset; limit is 1 to 100.

        Returns full upstream activity fields. Request subsequent pages explicitly.
        """
        if start < 0 or not 1 <= limit <= 100:
            raise ValueError("start must be nonnegative and limit must be 1 to 100")
        return read("/activitylist-service/activities/search/activities", start=start, limit=limit)

    @tool()
    def get_activities_by_date(start_date: str, end_date: str, activity_type: str = "", start: int = 0, limit: int = 20) -> str:
        """Read ONE PAGE of activities within inclusive dates (max 366 days).

        If the page is full, increase start by limit to continue; a page is not a
        complete history. Optional activity_type examples: running, cycling.
        """
        valid_range(start_date, end_date)
        if start < 0 or not 1 <= limit <= 100:
            raise ValueError("start must be nonnegative and limit must be 1 to 100")
        params = {"start": start, "limit": limit, "startDate": start_date, "endDate": end_date}
        if activity_type:
            params["activityType"] = activity_type
        return read("/activitylist-service/activities/search/activities", **params)

    @tool()
    def get_activity(activity_id: int | str) -> str:
        """Read full activity details using a positive int64 ID (a string avoids precision loss)."""
        value = str(activity_id)
        if not value.isascii() or not value.isdigit() or not 0 < int(value) <= 2**63 - 1:
            raise ValueError("activity_id must be a positive int64")
        return read(f"/activity-service/activity/{int(value)}")
