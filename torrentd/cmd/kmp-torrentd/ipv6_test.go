package main

import (
	"errors"
	"fmt"
	"net"
	"os"
	"syscall"
	"testing"
)

func TestAddressFamilyErrors(t *testing.T) {
	// O erro real do kernel sem IPv6, como o anacrolix/torrent devolve.
	listen := &net.OpError{Op: "listen", Net: "tcp6", Err: os.NewSyscallError("socket", syscall.EAFNOSUPPORT)}
	wrapped := fmt.Errorf("subsequent listen: %w", listen)
	for _, err := range []error{listen, wrapped, syscall.EPROTONOSUPPORT,
		errors.New("listen tcp6 :41891: socket: address family not supported by protocol")} {
		if !isAddressFamilyError(err) {
			t.Errorf("deveria reconhecer: %v", err)
		}
	}
	for _, err := range []error{syscall.EADDRINUSE, errors.New("permission denied")} {
		if isAddressFamilyError(err) {
			t.Errorf("não deveria reconhecer: %v", err)
		}
	}
}

func TestIPv6AvailableOnThisHost(t *testing.T) {
	// Só garante que a sonda não quebra nem deixa portas abertas; o resultado depende do host.
	_ = ipv6Available()
}
