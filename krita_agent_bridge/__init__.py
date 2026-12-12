# SPDX-License-Identifier: GPL-3.0-only
from krita import Krita

from .extension import AgentBridge

extension = AgentBridge(Krita.instance())
Krita.instance().addExtension(extension)
