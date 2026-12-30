"""Read an archived spin bank and synthesize one admissible pulse sequence."""
import json
import sys
import warnings
from time import monotonic
from itertools import islice

import numpy as np
from scipy.linalg import LinAlgWarning

from spectra import Scans
from search import Engine, Explorer
from polish import minimax, polish
from nearby import neighbors


class Solved(Exception):
    def __init__(self, U):
        self.U = U


def models(D, deadline):
    """Try increasingly tolerant root groupings, validating on the scans."""
    tried = set()
    best = np.inf
    for width in [0,256,2048]:
        groups = set()
        for tol in [1.e-8,5.e-10,2.e-7,3.e-6,3.e-5,2.e-4,.001,.004,.012]:
            if monotonic()>=deadline:
                return
            n = (D.tree[:,2]>tol).sum()
            if n in groups:
                continue
            groups.add(n)
            possibilities = list(D.branches(tol,width))
            if not possibilities:
                continue
            rep = possibilities[0]
            error = rep.error()
            key = (n,tuple(b.signs for b in possibilities),rep.inside.tobytes())
            if key in tried:
                continue
            tried.add(key)
            if error<best*1.1 or error<5e-7:
                best = min(best,error)
                yield error,possibilities


class Solver:
    def __init__(self,D,deadline,seed):
        self.D = D
        self.deadline = deadline
        self.rng = np.random.default_rng(seed)
        self.best = np.inf
        self.best_U = None
        self.corrections = 0
        self.large = []

    def check(self,U):
        if not np.isfinite(U).all():
            return np.inf
        err,peak,power = self.D.test(U)
        cost = max(err/(2e-6),peak/1e-7,power/1e-6)
        if cost<0.99999:
            raise Solved(U)
        if cost<self.best:
            self.best_U = U
            self.best = cost
        return cost

    def attempt(self,B,digits,force=False):
        U = B.waveforms(digits)
        cost = self.check(U)
        if (np.isfinite(cost) and (cost<1.e5 or force)
                and monotonic()<self.deadline and self.corrections<15):
            self.corrections += 1
            self.check(polish(self.D,U,self.deadline,steps=64))

    def scan_range(self,E,start,end):
        for first in range(start,end,16384):
            if monotonic()>=self.deadline:
                return
            codes = E.codes(np.arange(first,min(first+16384,end),dtype=np.int64))
            for digits in islice(E.scan(codes),4):
                self.attempt(E.branch,digits)

    def explore(self,X,steps,size=512):
        for _ in range(steps):
            if monotonic()>=self.deadline:
                break
            for digits in islice(X.step(size),3):
                self.attempt(X.branch,digits)

    def quick(self,error,branches):
        jobs = []
        for B in branches:
            if B.number==1:
                self.attempt(B,None,error>.001)
                continue
            E = Engine(B,margin=min(.005,max(1e-6,error*25)))
            if not E.impossible:
                jobs.append(E)
        # Exhaust small bounded sets. For large sets start by sampling
        # each branch before devoting substantial time to any one sign.
        for E in jobs:
            if E.number<=65536:
                self.scan_range(E,0,E.number)
            else:
                X = Explorer(E,self.rng)
                self.large.append(X)
                self.explore(X,3)
        if not self.large and error>1e-8:
            for E in jobs:
                self.near_best(E)

    def near_best(self,E):
        candidates = []
        for first in range(0,min(E.number,65536),512):
            if monotonic()>=self.deadline:
                return
            codes = E.codes(np.arange(first,min(first+512,E.number)))
            loss,high = E.scores(codes)
            k = np.argmin(loss)
            candidates.append((loss[k],E.decode(codes[:,k:k+1])[0]))
        for val,digits in sorted(candidates,key=lambda item:item[0])[:2]:
            self.attempt(E.branch,digits,True)

    def extended(self):
        # Alternate systematic enumeration with restarts of the population
        # search. Maintain separate progress for each sign choice.
        for _ in range(4):
            for X in self.large:
                self.explore(X,12)
        for X in self.large:
            if len(X.elites):
                self.check(X.branch.waveforms(X.elites[0]))
        positions = [0]*len(self.large)
        while monotonic()<self.deadline:
            done = True
            for i,X in enumerate(self.large):
                if monotonic()>=self.deadline:
                    return
                E = X.E
                if positions[i]>=E.number:
                    continue
                done = False
                if E.number>2**22:
                    self.explore(X,8)
                stop = min(positions[i]+65536,E.number)
                self.scan_range(E,positions[i],stop)
                positions[i] = stop
            if done:
                break

    def continuous(self):
        """Try a phase fit if ill-conditioning defeated root matching."""
        from continuous import seeds
        trials = []
        D = self.D
        with warnings.catch_warnings():
            warnings.simplefilter('ignore',LinAlgWarning)
            for i,U in enumerate(seeds(D,self.deadline)):
                self.check(U)
                # Use the peak projection when there is ample slack in
                # the window budget. Otherwise keep both penalty terms.
                slack = D.test(U)[2] < -0.08*D.budget
                project = i>=2 and slack
                U = polish(D,U,self.deadline,200 if project else 145,True,project)
                cost = self.check(U)
                if cost<1.e5:
                    trials.append((cost,U))
                if i>=7 and trials:
                    break
        for cost,U in sorted(trials,key=lambda item:item[0]):
            if monotonic()+6>=self.deadline:
                break
            if D.test(U)[2]<0:
                V = polish(D,U,self.deadline-6,700,True,True)
                self.check(V)
                if D.test(V)[2]>0:
                    self.check(polish(D,V,self.deadline,130,True))

    def run(self):
        approx = []
        isolated = []
        for error,branches in models(self.D,self.deadline):
            if branches[0].number==1:
                isolated.append((error,branches))
            if error < 2.e-6:
                self.quick(error,branches)
                if self.large and error<1.e-7:
                    break
            else:
                approx.append((error,branches))
        if self.large:
            self.extended()
        for error,branches in sorted(approx,key=lambda it:it[0])[:3]:
            if monotonic()>=self.deadline:
                break
            self.quick(error,branches)
        for radius in [2e-4,.002]:
            for err,branches in sorted(isolated,key=lambda it:it[0])[:2]:
                for B in branches:
                    if monotonic()>=self.deadline:
                        return
                    options = list(neighbors(B,self.deadline,radius))
                    scores = [self.check(U) for U in options]
                    for k in np.argsort(scores)[:2]:
                        if scores[k]<100000:
                            self.check(polish(self.D,options[k],self.deadline,100,True))
        if self.best_U is not None and monotonic()<self.deadline:
            self.check(polish(self.D,self.best_U,self.deadline,steps=160))


def safe_drive(D,U):
    # Even if a search exhausts its time allowance, respect the amplifier
    # limits. Scaling down any one angle can only improve every window.
    theta = np.minimum(2*np.arctan(abs(U.ravel())),D.peak)
    for start in range(len(theta)):
        ix = (start+np.arange(D.window))%len(theta)
        power = theta[ix]@theta[ix]
        if power>D.budget:
            theta[ix] *= np.sqrt(max(0,D.budget)/power)
    return np.tan(theta.reshape(U.shape)/2)*np.exp(1j*np.angle(U))


def solve(data, seconds=113.):
    deadline = monotonic()+seconds
    D = Scans(data)
    if np.max(abs(D.long-1))<1.95e-6 and np.max(abs(D.over))<1.95e-6:
        return np.zeros((D.s,D.n),complex)
    solver = Solver(D,deadline,352401)
    try:
        try:
            solver.run()
        except np.linalg.LinAlgError:
            pass
        if monotonic()<deadline:
            try:
                solver.continuous()
            except np.linalg.LinAlgError:
                pass
        if solver.best_U is not None and solver.best<100 and monotonic()<deadline:
            try:
                solver.check(minimax(D,solver.best_U,deadline))
            except np.linalg.LinAlgError:
                pass
    except Solved as done:
        return done.U
    if solver.best_U is not None:
        return safe_drive(D,solver.best_U)
    return np.zeros((D.s,D.n),complex)


if __name__=='__main__':
    request = json.load(sys.stdin)
    with np.errstate(divide='ignore',invalid='ignore',over='ignore',under='ignore'):
        U = solve(request)
    json.dump(np.stack([U.real,U.imag],axis=-1).tolist(),sys.stdout,allow_nan=False)
