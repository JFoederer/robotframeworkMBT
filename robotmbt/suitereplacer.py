# -*- coding: utf-8 -*-

# BSD 3-Clause License
#
# Copyright (c) 2022, J. Foederer
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice, this
#    list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
#    this list of conditions and the following disclaimer in the documentation
#    and/or other materials provided with the distribution.
#
# 3. Neither the name of the copyright holder nor the names of its
#    contributors may be used to endorse or promote products derived from
#    this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
# DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
# FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
# DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
# SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
# CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
# OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

from collections.abc import Iterator
from typing import Any

import robot.model
import robot.result
import robot.running.model as rmodel
from robot.api import logger
from robot.api.deco import library, keyword
from robot.libraries.BuiltIn import BuiltIn

from .suitedata import Suite, Scenario, Step
from .suiteprocessors import SuiteProcessor, ModelBased, Echo, Flatten

Robot = BuiltIn()


@library(scope="GLOBAL", listener='SELF')
class SuiteReplacer:
    def __init__(self, processor: str = 'robotmbt'):
        self.current_suite: robot.model.TestSuite | None = None
        self.mbt_anchor_suite: robot.model.TestSuite | None = None
        self.processor_name: str = processor
        self.processor: SuiteProcessor | None = None
        self.suite_gen: list[Iterator[Suite]] = []  # Generator for on-the-fly suite insertion
        self.test_case_gen: list[Iterator[Scenario]] = []  # Generator for on-the-fly test case insertion
        self.processor_options: dict[str, Any] = {}

    def load_processor(self):
        if self.processor_name.lower() == 'robotmbt':
            self.processor = ModelBased()
        elif self.processor_name.lower() == 'echo':
            self.processor = Echo()
        elif self.processor_name.lower() == 'flatten':
            self.processor = Flatten()
        else:
            self.processor = Robot.get_library_instance(self.processor_name)
        return self.processor

    @keyword(name="Treat this test suite Model-based")
    def treat_model_based(self, **kwargs):
        """
        Add this keyword to a suite setup to treat that test suite model-based.

        In a model-based test suite the test cases are used as building blocks for generating new
        test traces each run, rather than just following the traditional linear path. Based on the
        model info that is included in the test steps, the test cases are modifed, mixed and
        matched to create unique traces and achieve more test coverage quicker.

        Any arguments must be named arguments. They are passed on as options to the selected model-based
        processor. If an option was already set on library level (See: `Set model-based options` and
        `Update model-based options`, then these arguments take precedence over the library option and
        affect only the current test suite.
        """
        logger.info(f"Analysing Robot test suite '{self.current_suite.name}' for model-based execution.")
        local_settings = self.processor_options.copy()
        local_settings.update(kwargs)
        master_suite = self.__process_robot_suite(self.current_suite, parent=None)
        self.load_processor()
        modelbased_suite = self.processor.process_test_suite(master_suite, **local_settings)
        self.suite_gen = [iter(modelbased_suite.suites)]
        self.test_case_gen = [iter(modelbased_suite.scenarios)]
        self.__clearTestSuite(self.current_suite)
        self.mbt_anchor_suite = self.current_suite
        self.processor.next_scenario_request()
        self.processor.commit_next_scenario()
        self.add_next_new(self.mbt_anchor_suite)

    @keyword("Set model-based options")
    def set_model_based_options(self, **kwargs):
        """
        Use one or more named arguments to set any options as listed for the selected
        model-based processor. Removes all previously set options.
        """
        self.processor_options = kwargs

    @keyword("Update model-based options")
    def update_model_based_options(self, **kwargs):
        """
        Use one or more named arguments to set or update any options as listed for the selected
        model-based processor. Keeps any previously set options.
        """
        self.processor_options.update(kwargs)

    @keyword("Show model graph from exported file")
    def show_graph(self, json_file_path: str, graph_style: str = 'scenario'):
        """
        If your previously ran `Treat this test suite Model-based` with the option to export
        graph data to file, then this keyword can be used to directly draw a graph from the
        exported file, without the need to rerun the test suite. It is possible to select a
        different graph style than was used during the test run. If no graph style is selected,
        then the scenario graph style is used.
        """
        ModelBased().draw_graph_from_export_file(json_file_path, graph_style)

    def __process_robot_suite(self, in_suite: robot.model.TestSuite, parent: Suite | None) -> Suite:
        out_suite = Suite(in_suite.name, parent)
        out_suite.filename = in_suite.source

        if in_suite.setup and parent is not None:
            step_info = Step(in_suite.setup.name, *in_suite.setup.args, parent=out_suite)
            step_info.add_robot_dependent_data(Robot._namespace.get_runner(step_info.org_step).keyword)
            out_suite.setup = step_info
        if in_suite.teardown and parent is not None:
            step_info = Step(in_suite.teardown.name, *in_suite.teardown.args, parent=out_suite)
            step_info.add_robot_dependent_data(Robot._namespace.get_runner(step_info.org_step).keyword)
            out_suite.teardown = step_info
        for st in in_suite.suites:
            out_suite.suites.append(self.__process_robot_suite(st, parent=out_suite))
        for tc in in_suite.tests:
            scenario = Scenario(tc.name, parent=out_suite, og_tc=tc)
            if tc.setup:
                step_info = Step(tc.setup.name, *tc.setup.args, parent=scenario)
                step_info.add_robot_dependent_data(Robot._namespace.get_runner(step_info.org_step).keyword)
                scenario.setup = step_info
            if tc.teardown:
                step_info = Step(tc.teardown.name, *tc.teardown.args, parent=scenario)
                step_info.add_robot_dependent_data(Robot._namespace.get_runner(step_info.org_step).keyword)
                scenario.teardown = step_info
            last_gwt = None
            for step_def in tc.body:
                if isinstance(step_def, rmodel.Keyword):
                    step_info = Step(step_def.name, *step_def.args, parent=scenario, assign=step_def.assign,
                                     prev_gherkin_kw=last_gwt)
                    step_info.add_robot_dependent_data(Robot._namespace.get_runner(step_info.org_step).keyword)
                    scenario.steps.append(step_info)
                    if step_info.gherkin_kw:
                        last_gwt = step_info.gherkin_kw
                elif isinstance(step_def, rmodel.Var):
                    scenario.steps.append(Step('VAR', step_def.name, *step_def.value, parent=scenario))
                else:
                    unsupported_step = Step(str(step_def), parent=scenario)
                    unsupported_step.model_info['error'] = f"Robot construct not supported"
                    scenario.steps.append(unsupported_step)
            out_suite.scenarios.append(scenario)
        return out_suite

    def __clearTestSuite(self, suite: robot.model.TestSuite):
        suite.tests.clear()
        suite.suites.clear()

    def add_next_new(self, target_suite: robot.model.TestSuite):
        """
        Adds the next-in-line test case to the current running test suite. When needed,
        inserts all sub-suites leading up to the next test case.
        """
        try:
            new_suite = next(self.suite_gen[-1])
            self.suite_gen.append(iter(new_suite.suites))
            self.test_case_gen.append(iter(new_suite.scenarios))
            new_target = self.add_suite(new_suite, target_suite)
            self.add_next_new(new_target)
        except StopIteration:
            try:
                self.add_test(next(self.test_case_gen[-1]), target_suite)
            except StopIteration:
                pass

    @staticmethod
    def add_suite(subsuite: Suite, target_suite: robot.model.TestSuite) -> robot.model.TestSuite:
        new_suite = target_suite.suites.create(name=subsuite.name)
        new_suite.resource = target_suite.resource
        if subsuite.setup:
            new_suite.setup = rmodel.Keyword(name=subsuite.setup.keyword,
                                             args=subsuite.setup.posnom_args_str,
                                             type='setup')
        if subsuite.teardown:
            new_suite.teardown = rmodel.Keyword(name=subsuite.teardown.keyword,
                                                args=subsuite.teardown.posnom_args_str,
                                                type='teardown')
        return new_suite

    @staticmethod
    def add_test(tc: Scenario, target_suite: robot.model.TestSuite):
        new_tc = tc.og_tc.copy(name=tc.name, body=[])
        if tc.setup:
            new_tc.setup = rmodel.Keyword(name=tc.setup.keyword,
                                          args=tc.setup.posnom_args_str,
                                          type='setup')
        if tc.teardown:
            new_tc.teardown = rmodel.Keyword(name=tc.teardown.keyword,
                                             args=tc.teardown.posnom_args_str,
                                             type='teardown')
        for step in tc.steps:
            if step.keyword == 'VAR':
                new_tc.body.create_var(step.posnom_args_str[0], step.posnom_args_str[1:])
            else:
                new_tc.body.create_keyword(name=step.keyword, assign=step.assign, args=step.posnom_args_str)
        target_suite.tests.append(new_tc)

    def _fail_run_due_to_missing_targets(self):
        new_tc = self.current_suite.tests.create(name='Confirm exit criteria')
        new_tc.doc = """This is a generated test case. It is added with the intention of failing the test run when the
                        run is stopped before all requested targets are achieved."""
        new_tc.body.create_keyword(name='Log', args=(self.processor.target_summary(),))
        new_tc.body.create_keyword(name='Fail', args=('Not all targets achieved',))

    def _start_suite(self, suite: rmodel.TestSuite, result: robot.result.model.TestSuite):
        self.current_suite = suite

    def _end_suite(self, suite: rmodel.TestSuite, result: robot.result.model.TestSuite):
        if suite == self.mbt_anchor_suite:
            self.mbt_anchor_suite = None
        if not self.mbt_anchor_suite:
            return
        self.suite_gen.pop()
        self.test_case_gen.pop()
        self.current_suite = self.current_suite.parent
        self.add_next_new(self.current_suite)

    def _end_test(self, test_case: rmodel.TestCase, result: robot.result.model.TestCase):
        if not self.mbt_anchor_suite:
            return
        if not isinstance(self.processor, SuiteProcessor):
            raise TypeError("processor must be of type SuiteProcessor")
        if self.processor.are_all_targets_reached():
            self.processor.progress_report()
            logger.info(f"{self.processor.scenarios_committed} Scenarios completed for model. All targets achieved.")
            return
        if self.processor.is_any_limit_reached():
            if self.processor.are_there_targets():
                self._fail_run_due_to_missing_targets()
            self.mbt_anchor_suite = None
            return

        scenarios_in_buffer = self.processor.scenarios_pending
        if not scenarios_in_buffer:
            committed = self.processor.scenarios_committed
            logger.info(f"{committed} Scenario{'s' if committed != 1 else ''} completed. Looking to extend trace.")
            self.processor.progress_report()
        newly_added = self.processor.next_scenario_request()
        if not scenarios_in_buffer and not newly_added:
            if not self.processor.are_all_targets_reached():
                logger.info(f"Trace could not be extended.")
                self._fail_run_due_to_missing_targets()
                self.mbt_anchor_suite = None
                return

        if newly_added:
            result.tags.add('mbt trace extension')
            logger.info(f"MBT trace generation prepared {newly_added} new scenario{'s' if newly_added != 1 else ''}.")
        if not scenarios_in_buffer and self.processor.are_there_targets() and self.processor.are_all_targets_reached():
            logger.info("Processing stopped. All targets achieved.")
            return
        self.processor.commit_next_scenario()
        try:
            self.add_test(next(self.test_case_gen[-1]), self.current_suite)
        except StopIteration:
            # Happens when the newly committed scenario is in the next test suite.
            # The 'add test' for that suite is called in the end_suite listener.
            pass
