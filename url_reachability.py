"""Asynchronous, bounded HTTP reachability checks for manually entered links."""
from PySide6 import QtCore, QtNetwork


class UrlReachabilityChecker(QtCore.QObject):
    finished = QtCore.Signal(str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.manager = QtNetwork.QNetworkAccessManager(self)
        self.reply = None
        self.url = ""
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self._complete(False))

    def cancel(self):
        self.timer.stop()
        reply, self.reply = self.reply, None
        if reply is not None:
            reply.abort()
            reply.deleteLater()

    def check(self, url):
        self.cancel()
        self.url = url
        self.timer.start(7000)
        self._request(head=True)

    def _request(self, *, head):
        request = QtNetwork.QNetworkRequest(QtCore.QUrl(self.url))
        request.setTransferTimeout(5000)
        request.setAttribute(QtNetwork.QNetworkRequest.RedirectPolicyAttribute,
                             QtNetwork.QNetworkRequest.NoLessSafeRedirectPolicy)
        if not head:
            request.setRawHeader(b"Range", b"bytes=0-0")
        reply = self.manager.head(request) if head else self.manager.get(request)
        self.reply = reply
        reply.setReadBufferSize(1024)
        reply.finished.connect(lambda: self._finished(reply, head))
        if not head:
            reply.readyRead.connect(lambda: self._received(reply))

    def _received(self, reply):
        if self.reply is reply:
            status = reply.attribute(QtNetwork.QNetworkRequest.HttpStatusCodeAttribute) or 0
            if 200 <= status < 300:
                self._complete(True)

    def _finished(self, reply, head):
        if self.reply is not reply:
            return
        status = reply.attribute(QtNetwork.QNetworkRequest.HttpStatusCodeAttribute) or 0
        if head and status in (405, 501):
            self.reply = None
            reply.deleteLater()
            self._request(head=False)
            return
        self._complete(200 <= status < 300 and reply.error() == QtNetwork.QNetworkReply.NoError)

    def _complete(self, accepted):
        if self.reply is None:
            return
        url = self.url
        self.cancel()
        self.finished.emit(url, accepted)
