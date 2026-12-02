"""Tests for the cron scheduler."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from runflow_api.services.scheduler import (
    _cron_expression,
    _fire_single_trigger,
    _try_acquire_lock,
    run_scheduler_tick,
)


class TestCronExpression:
    def test_simple_hourly(self):
        config = {"mode": "simple", "interval": "hourly"}
        assert _cron_expression(config) == "0 * * * *"

    def test_simple_daily(self):
        config = {"mode": "simple", "interval": "daily", "hour": 9}
        assert _cron_expression(config) == "0 9 * * *"

    def test_simple_weekly(self):
        config = {"mode": "simple", "interval": "weekly", "hour": 10, "day_of_week": 1}
        assert _cron_expression(config) == "0 10 * * 1"

    def test_simple_monthly(self):
        config = {"mode": "simple", "interval": "monthly", "hour": 8, "day": 15}
        assert _cron_expression(config) == "0 8 15 * *"

    def test_simple_every_minutes(self):
        config = {"mode": "simple", "interval": "every_minutes", "minutes": 10}
        assert _cron_expression(config) == "*/10 * * * *"

    def test_advanced_mode(self):
        config = {"mode": "advanced", "cron": "30 4 * * 1-5"}
        assert _cron_expression(config) == "30 4 * * 1-5"

    def test_default_cron(self):
        config = {}
        assert _cron_expression(config) == "0 * * * *"


class TestTryAcquireLock:
    @pytest.mark.asyncio
    async def test_acquire_lock_success(self):
        """When lock is acquired, function returns True."""
        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = "lock_id_123"
        mock_session.execute.return_value = mock_result

        with patch(
            "runflow_api.services.scheduler.async_session_factory"
        ) as mock_factory:
            mock_factory.return_value.__aenter__.return_value = mock_session
            mock_factory.return_value.__aexit__.return_value = None

            result = await _try_acquire_lock("trigger_1", "202412021430")

            assert result is True
            mock_session.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_acquire_lock_already_exists(self):
        """When lock already exists, ON CONFLICT DO NOTHING returns None."""
        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_session.execute.return_value = mock_result

        with patch(
            "runflow_api.services.scheduler.async_session_factory"
        ) as mock_factory:
            mock_factory.return_value.__aenter__.return_value = mock_session
            mock_factory.return_value.__aexit__.return_value = None

            result = await _try_acquire_lock("trigger_1", "202412021430")

            assert result is False
            mock_session.commit.assert_called_once()


class TestRunSchedulerTick:
    @pytest.mark.asyncio
    async def test_double_tick_fires_once(self):
        """A second tick with the same fire_key should not fire again."""
        mock_trigger = MagicMock()
        mock_trigger.id = "trigger_123"
        mock_trigger.config = {"mode": "simple", "interval": "hourly"}

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [mock_trigger]
        mock_session.execute.return_value = mock_result

        with (
            patch(
                "runflow_api.services.scheduler.async_session_factory"
            ) as mock_factory,
            patch(
                "runflow_api.services.scheduler._try_acquire_lock"
            ) as mock_acquire,
            patch(
                "runflow_api.services.scheduler._fire_single_trigger"
            ) as mock_fire,
        ):
            mock_factory.return_value.__aenter__.return_value = mock_session
            mock_factory.return_value.__aexit__.return_value = None

            # First tick acquires lock
            mock_acquire.return_value = True
            mock_fire.return_value = True

            count1 = await run_scheduler_tick()
            assert count1 == 1
            mock_fire.assert_called_once()

            # Reset mocks
            mock_fire.reset_mock()
            mock_acquire.reset_mock()

            # Second tick - lock already exists
            mock_acquire.return_value = False

            count2 = await run_scheduler_tick()
            assert count2 == 0
            mock_fire.assert_not_called()

    @pytest.mark.asyncio
    async def test_multiple_triggers_independent_transactions(self):
        """Each trigger should be processed independently."""
        trigger1 = MagicMock()
        trigger1.id = "trigger_1"
        trigger1.config = {"mode": "simple", "interval": "hourly"}

        trigger2 = MagicMock()
        trigger2.id = "trigger_2"
        trigger2.config = {"mode": "simple", "interval": "hourly"}

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [trigger1, trigger2]
        mock_session.execute.return_value = mock_result

        with (
            patch(
                "runflow_api.services.scheduler.async_session_factory"
            ) as mock_factory,
            patch(
                "runflow_api.services.scheduler._try_acquire_lock"
            ) as mock_acquire,
            patch(
                "runflow_api.services.scheduler._fire_single_trigger"
            ) as mock_fire,
        ):
            mock_factory.return_value.__aenter__.return_value = mock_session
            mock_factory.return_value.__aexit__.return_value = None

            # First trigger succeeds, second trigger already locked
            mock_acquire.side_effect = [True, False]
            mock_fire.return_value = True

            count = await run_scheduler_tick()

            assert count == 1
            assert mock_acquire.call_count == 2
            assert mock_fire.call_count == 1

    @pytest.mark.asyncio
    async def test_trigger_error_does_not_affect_others(self):
        """An error on one trigger should not affect other triggers."""
        trigger1 = MagicMock()
        trigger1.id = "trigger_1"
        trigger1.config = {"mode": "simple", "interval": "hourly"}

        trigger2 = MagicMock()
        trigger2.id = "trigger_2"
        trigger2.config = {"mode": "simple", "interval": "hourly"}

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [trigger1, trigger2]
        mock_session.execute.return_value = mock_result

        with (
            patch(
                "runflow_api.services.scheduler.async_session_factory"
            ) as mock_factory,
            patch(
                "runflow_api.services.scheduler._try_acquire_lock"
            ) as mock_acquire,
            patch(
                "runflow_api.services.scheduler._fire_single_trigger"
            ) as mock_fire,
            patch("runflow_api.services.scheduler.logger") as mock_logger,
        ):
            mock_factory.return_value.__aenter__.return_value = mock_session
            mock_factory.return_value.__aexit__.return_value = None

            mock_acquire.return_value = True
            # First trigger raises an exception, second succeeds
            mock_fire.side_effect = [Exception("Database error"), True]

            count = await run_scheduler_tick()

            assert count == 1
            assert mock_fire.call_count == 2
            mock_logger.exception.assert_called_once()

    @pytest.mark.asyncio
    async def test_no_duplicate_key_error_on_concurrent_lock(self):
        """Concurrent attempts to lock the same fire_key should not raise."""
        mock_trigger = MagicMock()
        mock_trigger.id = "trigger_123"
        mock_trigger.config = {"mode": "simple", "interval": "hourly"}

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [mock_trigger]
        mock_session.execute.return_value = mock_result

        with (
            patch(
                "runflow_api.services.scheduler.async_session_factory"
            ) as mock_factory,
            patch(
                "runflow_api.services.scheduler._try_acquire_lock"
            ) as mock_acquire,
            patch(
                "runflow_api.services.scheduler._fire_single_trigger"
            ) as mock_fire,
        ):
            mock_factory.return_value.__aenter__.return_value = mock_session
            mock_factory.return_value.__aexit__.return_value = None

            # Simulate ON CONFLICT DO NOTHING (no exception, just returns False)
            mock_acquire.return_value = False

            # Should not raise any exception
            count = await run_scheduler_tick()
            assert count == 0
            mock_fire.assert_not_called()


class TestFireSingleTrigger:
    @pytest.mark.asyncio
    async def test_fire_trigger_in_own_transaction(self):
        """Each trigger firing should use its own session/transaction."""
        mock_trigger = MagicMock()
        mock_trigger.config = {"default_arguments": {"key": "value"}}

        mock_session = AsyncMock()

        with (
            patch(
                "runflow_api.services.scheduler.async_session_factory"
            ) as mock_factory,
            patch("runflow_api.services.scheduler.fire_trigger") as mock_fire,
        ):
            mock_factory.return_value.__aenter__.return_value = mock_session
            mock_factory.return_value.__aexit__.return_value = None

            result = await _fire_single_trigger(mock_trigger, mock_trigger.config)

            assert result is True
            mock_fire.assert_called_once_with(
                mock_session, mock_trigger, {"arguments": {"key": "value"}}
            )
            mock_session.commit.assert_called_once()
